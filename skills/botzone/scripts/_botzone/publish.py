"""Preview and verify a single source submission. Never retry a pending write."""

import hashlib
import re
import secrets
from pathlib import Path

from . import object_id, previews, session
from .bots import check_listing, inventory
from .forms import BOT_SWITCHES, Rejected, bot_switches, multipart, result, verify_switch
from .bot_receipt import receipt as read_receipt
from .bot_forms import CreateForm, matching
from .bot_write import check_ladder, check_target, locked_target, pending
from .session import Uncertain
from .writes import bot_directory, ensure_available, exclusive, persist, save_state, write_options
from . import bot_recovery
from .versions import public_bot

LIMIT = 4 * 1024 * 1024
REQUIRED = {"id", "name", "game", "source", "code", "description", "extension", *BOT_SWITCHES}


def arguments(sub):
    for action, label in (("create", "创建新 Bot"), ("publish", "给本人已有 Bot 发布新版本")):
        command = sub.add_parser(action, help=label + "，默认预览", allow_abbrev=False,
                                 description=label + "。核对预览后原命令加 --apply 账号ID。结果未知只用 --reconcile。")
        if action == "create":
            command.add_argument("game", help="平台表单中的游戏名")
            command.add_argument("name", help="Bot 名称，3 至 18 个字符")
            command.add_argument("language", help="平台编译器编号，例如 cpp17")
            command.add_argument("protocol", choices=("simple", "json"))
            command.add_argument("--persistent", action="store_true", help="启用长时运行，默认普通运行")
        else:
            command.add_argument("bot_id", type=object_id)
        command.add_argument("source", type=Path, help="已检查的单文件 UTF-8 源码，回查时填原路径，无需文件存在")
        command.add_argument("--description", help="新建默认使用游戏名，更新默认保留原简介")
        command.add_argument("--public", action="store_true", help="明确授权公开源码。更新不会更改可见性")
        write_options(command)
    check = sub.add_parser("check", help="只读检查创建条件，包括已占用的名称", allow_abbrev=False)
    check.add_argument("game", help="平台创建表单中的游戏名")
    check.add_argument("name", help="拟使用的 Bot 名称")
    check.add_argument("language", nargs="?", help="可与交互方式和源码一起填入，检查完整计划")
    check.add_argument("protocol", nargs="?", choices=("simple", "json"))
    check.add_argument("source", nargs="?", type=Path)
    check.add_argument("--description")
    check.add_argument("--persistent", action="store_true")
    check.add_argument("--public", action="store_true", help="仅检查开源计划，不提交")
    sub.add_parser("pending", help="查看当前账号待核实的 Bot 与天梯操作")
    repair = sub.add_parser("repair", allow_abbrev=False, help="核实原提交或修复已确认的创建运行设置差异")
    repair.add_argument("operation_id", help="bot.py pending 返回的 operation_id")
    repair.add_argument("confirmation", nargs="?", help="仅在保留开源勾选时，填写单独获准的公开确认码")
    write_options(repair)


def read_source(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("请提供一个已准备好的源码文件，不能使用目录或链接")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or b"\0" in data or not data.decode("utf-8-sig").strip():
        raise ValueError("源码为空、包含二进制数据或超过 4 MiB")
    return data


def create_checks(form, bots, args):
    rows = form.games.get(args.game.strip().casefold(), [])
    game_id, simple = rows[0] if len(rows) == 1 else (None, None)
    name = args.name.strip()
    conflicts = matching(bots, game_id, name) if game_id else []
    switches = {}
    for key, label in BOT_SWITCHES.items():
        try:
            verify_switch(key, form.switches.get(key, {}))
            switches[label] = True
        except ValueError:
            switches[label] = False
    compilers = sorted(c for c in form.compilers if re.fullmatch(r"[a-zA-Z0-9_+-]{1,16}", c))
    description = (args.description if args.description is not None else args.game).strip()
    checks = dict(form=REQUIRED <= form.fields and not form.unavailable, game=bool(game_id),
                  name_length=3 <= len(name) <= 18, name_available=not conflicts if game_id else None,
                  description=1 <= len(description) <= 100, switches=all(switches.values()),
                  language=args.language in compilers if args.language else None,
                  protocol=(args.protocol != "simple" or simple is True) if args.protocol else None)
    return dict(game_id=game_id, language_ids=compilers, supports_simple_io=simple,
                controls=switches, conflicts=conflicts, checks=checks)


def preflight(client, args):
    """Report independent blockers, including those hidden by an existing name."""
    html = client.html("/mybots")
    account = client.identity(html)["account_id"]
    form = CreateForm()
    form.feed(html)
    form.close()
    result = create_checks(form, inventory(html), args)
    checks = result["checks"]
    checks["account"] = True
    check_ladder(account, None)
    game_id, name = result["game_id"], args.name.strip()
    folder = bot_directory(account)
    checks["no_pending"] = None
    if game_id:
        with exclusive(folder):
            try:
                ensure_available(folder, account, None, game_id, name)
                for bot_id in result["conflicts"]:
                    ensure_available(folder, account, bot_id, game_id, name)
                    check_ladder(account, bot_id)
                checks["no_pending"] = True
            except Uncertain:
                checks["no_pending"] = False
    checks["source"] = None
    if args.source is not None:
        try:
            source = read_source(args.source)
        except (OSError, ValueError):
            checks["source"] = False
        else:
            result.update(bytes=len(source), sha256=hashlib.sha256(source).hexdigest())
            checks["source"] = True
    blockers = [key for key, ok in checks.items() if ok is False]
    complete = args.source is not None and all(value is not None for value in checks.values())
    return dict(result, action="check", account_id=account, game=args.game.strip(), name=name, dry_run=True,
                language=args.language, protocol=args.protocol, persistent=args.persistent, open_source=args.public,
                blockers=blockers, complete=complete, ready_to_create=complete and not blockers,
                only_name_conflict=complete and blockers == ["name_available"] and len(result["conflicts"]) == 1,
                ready_to_submit=False)


def target(html, args, account, source):
    form = CreateForm()
    form.feed(html)
    form.close()
    if not REQUIRED <= form.fields:
        raise ValueError("无法识别 Bot 提交表单")
    if form.unavailable.intersection({"source", "id", "code", "description"}):
        raise ValueError("源码、目标或简介字段已禁用，停止提交")
    bots = inventory(html)
    if args.action == "create":
        report = create_checks(form, bots, args)
        if not all(report["checks"].values()):
            reasons = "、".join(key for key, ok in report["checks"].items() if not ok)
            raise ValueError(f"创建条件未通过（{reasons}），请用 bot.py check 查看")
        game_id = report["game_id"]
        game, name = args.game.strip(), args.name.strip()
        plan = dict(bot_id=None, game=game, game_id=game_id, name=name, language=args.language,
                    simple_io=args.protocol == "simple", persistent=args.persistent, open_source=args.public,
                    base_version_id=None, expected_version=0, description=game)
    else:
        if args.bot_id not in {b["bot_id"] for b in bots}:
            raise ValueError("目标不在本人 Bot 列表")
        live = public_bot(args.bot_id)
        check_listing(bots, live)
        if (live["author_id"] != account or live["disabled"] is not False
                or matching(bots, live["game_id"], live["name"]) != [args.bot_id]):
            raise ValueError("线上作者、游戏、名称或版本状态不符")
        if args.public and not live["open_source"]:
            raise ValueError("不能通过发布新版本将闭源 Bot 改为开源")
        plan = {k: live[k] for k in ("bot_id", "game", "game_id", "name", "simple_io",
                                    "persistent", "open_source", "description")}
        plan.update(language=live["latest_extension"], base_version_id=live["version_id"],
                    base_description=live["description"],
                    expected_version=live["version"] + 1)
    if plan["language"] not in form.compilers or not re.fullmatch(r"[a-zA-Z0-9_+-]{1,16}", plan["language"]):
        raise ValueError("无法识别平台编译器编号")
    if args.description is not None:
        plan["description"] = args.description.strip()
    if not plan["description"] or len(plan["description"]) > 100:
        raise ValueError("请用 --description 提供 1 至 100 个字符的简介")
    suffix = args.source.suffix
    filename = "submission" + (suffix if re.fullmatch(r"\.[A-Za-z0-9_-]{1,16}", suffix) else "")
    return dict(plan, action=args.action, account_id=account, filename=filename, bytes=len(source),
                sha256=hashlib.sha256(source).hexdigest())


def submission(plan, source):
    fields = dict(id=plan["bot_id"] or "", description=plan["description"], code="")
    if not plan["bot_id"]:
        fields.update(name=plan["name"], game=plan["game_id"], extension=plan["language"])
        fields.update(bot_switches(plan))
    return multipart(fields, "source", plan["filename"], source)


def reconcile(args, client, path, state, html):
    plan = state["plan"]
    if args.action == "create" and (args.language != plan["language"] or (args.protocol == "simple") != plan["simple_io"]
                                    or args.persistent != plan["persistent"] or args.public != plan["open_source"]):
        raise ValueError("请使用原创建参数，或通过 bot.py pending 按操作编号回查")
    if args.action != "repair":
        if args.description is not None and args.description.strip() != plan["description"]:
            raise ValueError("请核对原提交参数")
        if any(p != path and p.is_file() for p in path.parent.parent.glob("*/" + path.name)):
            raise ValueError("多个账号存在相同目标，请用 bot.py pending 确认并按操作编号回查")
    return dict(bot_recovery.confirm(client, path, state, html), reconciled=True)


def validate(args):
    if args.action == "repair" and args.confirmation and not args.apply:
        raise ValueError("公开确认码只能用于授权执行")
    if args.action == "check":
        if (args.language is not None or args.protocol is not None) and args.source is None:
            raise ValueError("完整检查请同时提供语言、交互方式和源码文件")


def execute(args):
    if args.action == "check":
        return preflight(session.Session(), args)
    if args.action == "pending":
        return pending(session.Session())
    source = None if args.reconcile or args.action == "repair" else read_source(args.source)
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            return reconcile(args, client, path, state, html)
        if args.action == "repair":
            return bot_recovery.repair(client, args, path, state, html)
        preview = previews.Preview(path, account, args.action, previews.local_path(args.source),
                                   args.description, args.public, getattr(args, "language", None),
                                   getattr(args, "protocol", None), getattr(args, "persistent", None))
        if not args.apply:
            preview.begin()
        plan = target(html, args, account, source)
        check_target(path.parent, plan)
        if plan["open_source"] and not args.public:
            warning = "此 Bot 已开源。请单独取得公开授权后加 --public 重新预览。"
            if args.apply:
                raise ValueError(warning)
            return dict(plan, dry_run=True, status="preview", ready_to_submit=False, warning=warning)
        if not args.apply:
            preview.save(plan)
            return dict(plan, dry_run=True, status="preview", ready_to_submit=True)
        if preview.take() != plan:
            raise ValueError("源码、目标、设置已变化，请重新预览")
        body = submission(plan, source)
        previews.invalidate(path)
        state = save_state(path, plan, True, operation_id="release-" + secrets.token_hex(12),
                           status="pending", phase="submit")
        try:
            data = result(client.fetch("/mybots/create", **body)[0])
            state.update(acknowledged=True, **read_receipt(data, plan))
            persist(path, state)
        except Rejected:
            path.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
            bot_recovery.uncertain(path, state, exc, "submit")
        receipt = bot_recovery.confirm(client, path, state)
        return dict(receipt, has_warnings=bool(data.get("warnings")))
