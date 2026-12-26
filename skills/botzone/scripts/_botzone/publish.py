"""Preview and verify a single source submission. Never retry a pending write."""

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from . import ID, object_id, session, timestamp
from .bots import download, inventory
from .forms import Rejected, multipart, result
from .bot_write import check_pending_create, locked_target, save_state, write_options
from .session import Uncertain
from .versions import public_bot

LIMIT = 4 * 1024 * 1024


def arguments(sub):
    for action, label in (("create", "创建新 Bot"), ("publish", "给本人已有 Bot 发布新版本")):
        command = sub.add_parser(action, help=label + "，默认预览", allow_abbrev=False,
                                 description=label + "。先预览，核对后原命令加 --apply 账号ID。")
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


def read_source(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("请提供一个已准备好的源码文件，不能使用目录或链接")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or b"\0" in data or not data.decode("utf-8-sig").strip():
        raise ValueError("源码为空、包含二进制数据或超过 4 MiB")
    return data


class CreateForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.fields = set()
        self.games = {}
        self.compilers = set()
        self.select = self.option = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.active = a.get("id") == "frmCreateBot"
        if not self.active:
            return
        if tag in ("input", "select", "textarea"):
            self.fields.add(a.get("name"))
        if tag == "select":
            self.select = a.get("name")
        if tag == "option" and "disabled" not in a:
            value = a.get("value", "")
            if self.select == "game" and re.fullmatch(ID, value):
                self.option = (value, a.get("data-enable-simpleio") == "true")
            if self.select == "extension":
                self.compilers.add(value)

    def handle_data(self, text):
        if self.option and text.strip():
            self.games.setdefault(text.strip().casefold(), []).append(self.option)

    def handle_endtag(self, tag):
        if tag == "option":
            self.option = None
        if tag == "select":
            self.select = None
        if tag == "form":
            self.active = False


def matching(bots, game_id, name):
    return [b["bot_id"] for b in bots if b["game_id"] == game_id
            and b["name"].casefold() == name.casefold()]


def check_listing(bots, live):
    rows = [b for b in bots if b["bot_id"] == live["bot_id"]]
    if len(rows) != 1:
        raise ValueError("无法唯一确定本人 Bot")
    row = rows[0]
    for field, detail in (("open_source", "open_source"), ("extension", "latest_extension"), ("version", "version")):
        if row[field] is not None and row[field] != live[detail]:
            raise ValueError("本人列表和版本详情不一致，请稍后重新核实")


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
        for key, enabled in (("simpleio", plan["simple_io"]), ("enable_keep_running", plan["persistent"]),
                             ("opensource", plan["open_source"])):
            if enabled:
                fields[key] = "on"
    return multipart(fields, "source", plan["filename"], source)


def confirm(client, plan, response_id=None):
    account = plan["account_id"]
    bots = inventory(client.require(account))
    matches = matching(bots, plan["game_id"], plan["name"])
    if len(matches) != 1 or any(value and matches[0] != value for value in (plan["bot_id"], response_id)):
        raise Uncertain("无法唯一确认提交目标，请核对本人 Bot 列表")
    bot = matches[0]
    live = public_bot(bot)
    check_listing(bots, live)
    expected = {k: plan[k] for k in ("game_id", "name", "description", "simple_io", "persistent", "open_source")}
    expected.update(author_id=account, version=plan["expected_version"], latest_extension=plan["language"])
    if any(live[k] != v for k, v in expected.items()) or live["version_id"] == plan["base_version_id"]:
        raise Uncertain("无法确认新版本或线上设置，请核对版本列表")
    _, evidence = download(live, live, True, client=client)
    if evidence["sha256"] != plan["sha256"]:
        raise Uncertain("线上源码与提交内容不符，请核对版本")
    return dict(created=True, action=plan["action"], compilation="unknown", runtime="unknown",
                bot_id=bot, version=live["version"], version_id=live["version_id"], sha256=plan["sha256"],
                verified_at=timestamp(), account_id=account)


def execute(args):
    source = None if args.reconcile else read_source(args.source)
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            receipt = confirm(client, state["plan"], state["response_id"])
            path.unlink()
            return dict(receipt, reconciled=True)
        plan = target(client.require(account) if args.apply else html, args, account, source)
        if args.action == "publish":
            check_pending_create(path.parent, plan)
        if not args.apply:
            save_state(path, plan, False)
            return dict(plan, dry_run=True, ready_to_submit=True)
        if not state or state["plan"] != plan:
            raise ValueError("没有匹配的预览或源码、目标、设置已变化，请去掉 --apply 账号ID 重新预览")
        if plan["open_source"] and not args.public:
            raise ValueError("公开源码需明确授权并指定 --public")
        body = submission(plan, source)
        save_state(path, plan, True)
        try:
            data = result(client.fetch("/mybots/create", **body)[0])
            response_id = data["bot"]["_id"]
            if not re.fullmatch(ID, response_id):
                raise ValueError
            save_state(path, plan, True, response_id)
            receipt = confirm(client, plan, response_id)
        except Rejected:
            path.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
            raise Uncertain("提交尚未核实，请用原命令去掉 --apply 账号ID 并加 --reconcile，勿重复提交") from None
        path.unlink()
        return dict(receipt, has_warnings=bool(data.get("warnings")))
