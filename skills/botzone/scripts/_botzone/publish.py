"""Pin an account, a create/update target and exactly one source submission."""

import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from history import download, inventory
from . import ID, object_id, timestamp
from .forms import mode, multipart, result
from .session import Uncertain
from .versions import public_bot


def arguments(sub):
    command = sub.add_parser("publish", help="核对或提交一个版本，默认只预览")
    command.add_argument("folder", type=Path)
    command.add_argument("--author-id", type=object_id, required=True)
    command.add_argument("--allow-public", action="store_true", help="明确允许这次提交公开源码")
    mode(command)
    command.add_argument("--reconcile", action="store_true", help="回读待确认的提交并补写本地回执，不提交")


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


def matching(bots, manifest, game_id):
    return [b["bot_id"] for b in bots if b["game_id"] == game_id
            and b["name"].casefold() == manifest["name"].casefold()]


def settings(manifest, author, game_id):
    return dict(name=manifest["name"], author_id=author, game_id=game_id,
                simple_io=manifest["simple_io"], persistent=manifest["persistent"],
                open_source=manifest["visibility"] == "public", latest_extension=manifest["language"])


def check(live, expected):
    conflicts = [k for k, v in expected.items() if live.get(k) != v]
    if conflicts:
        raise ValueError("线上目标或版本不符：" + ", ".join(conflicts))


def target(html, manifest, author):
    form = CreateForm()
    form.feed(html)
    form.close()
    rows = form.games.get(manifest["game"].casefold(), [])
    required = {"id", "name", "game", "source", "code", "description", "extension",
                "simpleio", "enable_keep_running", "opensource"}
    if len(rows) != 1 or manifest["language"] not in form.compilers or not required <= form.fields:
        raise ValueError("游戏、编译器或提交表单不匹配，请核对管理页")
    game_id, simple = rows[0]
    if manifest["simple_io"] and not simple:
        raise ValueError("此游戏不支持简单交互")
    bots = inventory(html)
    bot = manifest["bot_id"]
    if bot:
        if not manifest.get("base_version_id") or bot not in {b["bot_id"] for b in bots}:
            raise ValueError("未锁定基线版本或目标不在本人列表")
        live = public_bot(bot)
        check(live, dict(settings(manifest, author, game_id), version_id=manifest["base_version_id"], disabled=False))
        version = live["version"] + 1
    else:
        if matching(bots, manifest, game_id) or manifest.get("base_version_id"):
            raise ValueError("已有同名 Bot 或提供了基线版本，请核对更新目标")
        version = 0
    return dict(account_id=author, bot_id=bot, game_id=game_id, expected_version=version,
                base_version_id=manifest.get("base_version_id"), sha256=manifest["sha256"],
                name=manifest["name"], visibility=manifest["visibility"], language=manifest["language"],
                simple_io=manifest["simple_io"], persistent=manifest["persistent"],
                description=manifest["description"], data_version=manifest.get("data_version"),
                storage=manifest.get("storage"))


def submission(manifest, plan, source):
    if hashlib.sha256(source).hexdigest() != plan["sha256"]:
        raise ValueError("提交件已发生变化")
    fields = dict(id=plan["bot_id"] or "", description=plan["description"], code="")
    if not plan["bot_id"]:
        fields.update(name=plan["name"], game=plan["game_id"], extension=plan["language"])
        for name, enabled in (("simpleio", plan["simple_io"]), ("enable_keep_running", plan["persistent"]),
                              ("opensource", plan["visibility"] == "public")):
            if enabled:
                fields[name] = "on"
    return multipart(fields, "source", manifest["artifact"], source)


def confirm(client, manifest, plan, response_id=None):
    author, game_id = plan["account_id"], plan["game_id"]
    matches = matching(inventory(client.require(author)), manifest, game_id)
    bot = plan["bot_id"] or (matches[0] if len(matches) == 1 else None)
    if not bot or bot not in matches or (response_id is not None and bot != response_id):
        raise Uncertain("无法唯一确认已创建的 Bot，请核对版本列表。")
    live = public_bot(bot)
    check(live, dict(settings(manifest, author, game_id), version=plan["expected_version"],
                     description=manifest["description"]))
    if live["version_id"] == plan["base_version_id"]:
        raise Uncertain("未确认新版本，请核对版本列表。")
    _, evidence = download(live, live, True, client=client)
    if evidence["sha256"] != manifest["sha256"]:
        raise Uncertain("线上源码指纹与提交件不符，请核对版本。")
    receipt = dict(created=True, compilation="unknown", runtime="unknown", bot_id=bot,
                   version=live["version"], version_id=live["version_id"], sha256=manifest["sha256"],
                   recorded_at=timestamp(), origin="script", author_id=author)
    if "storage" in manifest:
        receipt.update(data_version=manifest["data_version"], storage=manifest["storage"])
    return receipt


def publish(client, args, manifest, write_json):
    pending = args.folder / "submission.pending.json"
    if args.reconcile:
        if args.apply or args.dry_run or not pending.is_file() or pending.is_symlink():
            raise ValueError("--reconcile 仅用于待确认的提交，不能与预览或执行组合")
        plan = json.loads(pending.read_text(encoding="utf8"))
        if plan["account_id"] != args.author_id or any(plan[k] != manifest.get(k) for k in plan
                                                      if k not in ("account_id", "game_id", "expected_version")):
            raise ValueError("待确认提交与账号或清单不符")
        receipt = confirm(client, manifest, plan)
    else:
        if pending.exists() or pending.is_symlink():
            raise Uncertain("已有待确认提交，先用 publish --reconcile 回读，勿重提。")
        plan = target(client.require(args.author_id), manifest, args.author_id)
        if not args.apply:
            return dict(plan, dry_run=True, ready_to_submit=True)
        if plan["visibility"] == "public" and not args.allow_public:
            raise ValueError("公开源码需要明确授权并指定 --allow-public")
        body = submission(manifest, plan, (args.folder / manifest["artifact"]).read_bytes())
        write_json(pending, plan)
        try:
            data = result(client.fetch("/mybots/create", **body)[0])
            response_id = data["bot"]["_id"]
            if not re.fullmatch(ID, response_id):
                raise ValueError
            receipt = confirm(client, manifest, plan, response_id)
            receipt["has_warnings"] = bool(data.get("warnings"))
        except (ValueError, KeyError, TypeError, OSError):
            raise Uncertain("提交尚未核实，使用 publish --reconcile 回读，勿重复提交。") from None
    write_json(args.folder / "receipt.json", receipt)
    pending.unlink()
    return receipt
