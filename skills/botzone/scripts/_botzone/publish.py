"""Preview and verify a single source submission. Never retry a pending write."""

import hashlib
import re
import secrets
from pathlib import Path

from . import ID, object_id, session
from .bots import check_listing, inventory
from .forms import BOT_SWITCHES, Rejected, bot_switches, multipart, result, verify_switch
from .bot_forms import CreateForm, matching
from .bot_write import check_target, locked_target, pending
from .writes import persist, save_state, write_options
from . import bot_recovery
from .versions import public_bot

LIMIT = 4 * 1024 * 1024


def arguments(sub):
    for action, label in (("create", "创建新 Bot"), ("publish", "给本人已有 Bot 发布新版本")):
        command = sub.add_parser(action, help=label + "，默认预览", allow_abbrev=False,
                                 description=label + "。核对预览后原命令加 --apply 账号ID 预览编号。结果未知只用 --reconcile。")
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
        write_options(command, bind=True)
    sub.add_parser("pending", help="查看当前账号待核实的 Bot 与天梯操作")
    repair = sub.add_parser("repair", allow_abbrev=False, help="核实原提交或修复已确认的创建运行设置差异")
    repair.add_argument("operation_id", help="bot.py pending 返回的 operation_id")
    write_options(repair, bind=True)


def read_source(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("请提供一个已准备好的源码文件，不能使用目录或链接")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or b"\0" in data or not data.decode("utf-8-sig").strip():
        raise ValueError("源码为空、包含二进制数据或超过 4 MiB")
    return data


def target(html, args, account, source):
    form = CreateForm()
    form.feed(html)
    form.close()
    required = {"id", "name", "game", "source", "code", "description", "extension",
                "simpleio", "enable_keep_running", "opensource"}
    if not required <= form.fields:
        raise ValueError("无法识别 Bot 提交表单")
    bots = inventory(html)
    if args.action == "create":
        for name in BOT_SWITCHES:
            verify_switch(name, form.switches.get(name, {}))
        rows = form.games.get(args.game.strip().casefold(), [])
        if len(rows) != 1:
            raise ValueError("无法唯一识别游戏，请核对平台游戏名")
        game_id, simple = rows[0]
        game, name = args.game.strip(), args.name.strip()
        if not 3 <= len(name) <= 18 or matching(bots, game_id, name):
            raise ValueError("Bot 名称应为 3 至 18 个字符，且同一游戏下不能重名")
        if args.protocol == "simple" and not simple:
            raise ValueError("此游戏不支持简单交互")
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


def record_receipt(state, data):
    bot = data["bot"]
    bot_id = bot["_id"]
    if not isinstance(bot_id, str) or not re.fullmatch(ID, bot_id):
        raise ValueError
    state.update(response_id=bot_id, acknowledged=True)
    plan = state["plan"]
    if plan["bot_id"] and plan["bot_id"] != bot_id:
        state["receipt_conflict"] = True
    versions = bot.get("versions")
    ids = [data.get("version_id"), bot.get("version_id")]
    if versions:
        last = versions[-1]
        ids.append(last.get("_id") if isinstance(last, dict) else last)
        if len(versions) != plan["expected_version"] + 1:
            state["receipt_conflict"] = True
    for value in ids:
        if value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(ID, value) or value != state.get("version_id", value):
            state["receipt_conflict"] = True
        else:
            state["version_id"] = value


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


def execute(args):
    if args.action == "pending":
        return pending(session.Session())
    source = None if args.reconcile or args.action == "repair" else read_source(args.source)
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            return reconcile(args, client, path, state, html)
        if args.action == "repair":
            return bot_recovery.repair(client, args, path, state, html)
        plan = target(html, args, account, source)
        check_target(path.parent, plan)
        if not args.apply:
            token = "release-" + secrets.token_hex(12)
            save_state(path, plan, False, operation_id=token)
            return dict(plan, preview_id=token, dry_run=True, status="preview", ready_to_submit=True)
        if (not state or state["plan"] != plan or state.get("operation_id") != args.preview_id):
            raise ValueError("没有匹配的预览或源码、目标、设置已变化，请重新预览")
        if plan["open_source"] and not args.public:
            raise ValueError("公开源码需明确授权并指定 --public")
        body = submission(plan, source)
        state.update(pending=True, status="pending", phase="submit")
        persist(path, state)
        try:
            data = result(client.fetch("/mybots/create", **body)[0])
            record_receipt(state, data)
            persist(path, state)
        except Rejected:
            path.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
            bot_recovery.uncertain(path, state, exc, "submit")
        receipt = bot_recovery.confirm(client, path, state)
        return dict(receipt, has_warnings=bool(data.get("warnings")))
