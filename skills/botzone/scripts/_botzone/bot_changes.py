"""Preview one setting change or deletion of an owned Bot, then verify the result."""

import hashlib
import json
import secrets
import time
from html.parser import HTMLParser

from . import object_id, session, versions
from .bots import check_listing, inventory
from .bot_write import check_pending_create, locked_target
from .writes import save_state, write_options
from .forms import Rejected, post
from .publish import CreateForm, matching
from .session import Uncertain
from .versions import public_bot

FIELDS = {
    "description": ("description", None),
    "persistent": ("persistent", ("on", "off")),
    "protocol": ("simple_io", ("simple", "json")),
    "visibility": ("open_source", ("public", "private")),
}
CHECKBOXES = {"enable_keep_running": "persistent", "simpleio": "simple_io", "opensource": "open_source"}
CONFIRM_SECONDS = 600


def arguments(sub):
    for action, label in (("edit", "修改本人 Bot 的一个设置，不发版"), ("delete", "删除本人整个 Bot，涉及所有版本")):
        cmd = sub.add_parser(action, help=label + "，默认预览", allow_abbrev=False,
                             description=label + "。默认预览。删除或提交开源勾选（含保留开源）须先单独获准。")
        cmd.add_argument("bot_id", type=object_id, help="本人 Bot 的完整 ID")
        if action == "edit":
            cmd.add_argument("field", choices=FIELDS)
            cmd.add_argument("value", help="简介、on/off、simple/json 或 public/private。运行和交互设置影响所有版本")
        cmd.add_argument("confirmation", nargs="?", help="删除或提交开源勾选时，填获准的本次确认码，10 分钟内有效")
        write_options(cmd)


class Controls(HTMLParser):
    """Check the same controls the management page would submit."""

    def __init__(self, html):
        super().__init__()
        self.edit = self.games = False
        self.items = []
        self.removable = set()
        self.listed = []
        self.fields = {}
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.edit = a.get("id") == "frmModifyBot"
        name = a.get("name")
        if a.get("id") == "games":
            self.games = True
        if tag == "li":
            self.items.append(([], []))
        if tag == "a" and a.get("data-botid"):
            self.listed.append(a["data-botid"])
            if self.items:
                self.items[-1][0].append(a["data-botid"])
        if self.items and tag == "a" and name == "btnRemoveBot":
            disabled = ("disabled" in a or a.get("aria-disabled") == "true"
                        or "disabled" in (a.get("class") or "").split())
            self.items[-1][1].append(not disabled)
        if self.edit and tag in ("input", "textarea") and name:
            if name in self.fields:
                raise ValueError("修改表单字段重复")
            self.fields[name] = (tag, a)

    def handle_endtag(self, tag):
        if tag == "li" and self.items:
            ids, buttons = self.items.pop()
            if len(ids) == 1 and buttons == [True]:
                self.removable.add(ids[0])
        if tag == "form":
            self.edit = False

    def verify_list(self, bots):
        if (not self.games or "botid" not in self.fields or self.items
                or sorted(self.listed) != sorted(b["bot_id"] for b in bots)):
            raise ValueError("无法确认本人 Bot 列表完整，禁止推断目标或删除结果")

    def verify_edit(self, html, game_id, simple):
        for name in ("botid", "description", *CHECKBOXES):
            tag, attrs = self.fields.get(name, (None, {}))
            if not tag or (name != "simpleio" and "disabled" in attrs):
                raise ValueError("修改表单不完整或已禁用")
            if name in CHECKBOXES and (attrs.get("type") != "checkbox" or attrs.get("value", "on") != "on"):
                raise ValueError("无法识别平台开关")
        if simple:
            # The modify checkbox starts disabled. The selected game's option enables it.
            form = CreateForm()
            form.feed(html)
            form.close()
            support = [enabled for rows in form.games.values() for game, enabled in rows if game == game_id]
            if support != [True]:
                raise ValueError("无法确认该游戏支持简单交互")


def snapshot(html, bot_id, account):
    bots = inventory(html)
    rows = [b for b in bots if b["bot_id"] == bot_id]
    if len(rows) != 1:
        raise ValueError("无法在当前账号列表中唯一确认目标 Bot")
    row = rows[0]
    live = public_bot(bot_id, include_history=True)
    if live["author_id"] != account or live["bot_id"] != bot_id or live["deleted"] is not False:
        raise ValueError("目标、作者或删除状态不符")
    if matching(bots, live["game_id"], live["name"]) != [bot_id]:
        raise ValueError("同一游戏存在重名 Bot 或目标不一致，请先核实")
    check_listing(bots, live)
    for name in ("name", "game_id", "description", "version", "open_source", "simple_io", "persistent"):
        if row[name] is None or row[name] != live[name]:
            raise ValueError("本人列表与版本详情不一致或设置缺失，已停止")
    settings = {key: live[key] for key, _ in FIELDS.values()}
    return dict(account_id=account, bot_id=bot_id, name=live["name"], game=live["game"], game_id=live["game_id"],
                version_id=live["version_id"], version_count=live["version"] + 1, ranked=live["ranked"],
                history_sha256=hashlib.sha256(json.dumps(live["history"]).encode()).hexdigest(),
                latest_disabled=live["disabled"], language=live["latest_extension"], settings=settings)


def requested_value(args):
    if args.action == "delete":
        return None
    _, values = FIELDS[args.field]
    if values:
        if args.value not in values:
            raise ValueError(f"{args.field} 只能填 {' 或 '.join(values)}")
        return args.value == values[0]
    text = args.value.strip()
    if not 1 <= len(text) <= 100 or "\0" in text:
        raise ValueError("简介应为 1 至 100 个字符")
    return text


def prepare(args, html, account, value):
    current = snapshot(html, args.bot_id, account)
    controls = Controls(html)
    if args.action == "delete":
        controls.verify_list(inventory(html))
        if args.bot_id not in controls.removable:
            raise ValueError("无法识别删除 Bot 控件")
        return dict(current, action="delete", change_required=True, confirmation_required=True,
                    warning="将删除整个 Bot，涉及全部历史版本。无法保证恢复，请单独确认。")
    key = FIELDS[args.field][0]
    before = current["settings"]
    after = dict(before, **{key: value})
    controls.verify_edit(html, current["game_id"], after["simple_io"])
    # The server expects the entire form. Even keeping a public Bot public
    # could undo another client's switch to private between the GET and POST.
    sends_public = before != after and after["open_source"]
    plan = dict(current, action="edit", field=args.field, after=after, change_required=before != after,
                confirmation_required=sends_public)
    warnings = []
    if args.field in ("persistent", "protocol"):
        warnings.append("运行和交互设置修改后立即影响所有版本。")
    if sends_public:
        if before["open_source"]:
            warnings.append("提交会保留开源勾选。若他人同时改为闭源，可能重新公开源码。请单独确认允许公开。")
        else:
            warnings.append("将把闭源 Bot 改为开源，所有人都能查看源码。需单独确认，改回闭源也无法收回副本。")
    if warnings:
        if sends_public:
            warnings.append("请勿从其他客户端同时改设置或发布新版。")
        plan["warning"] = "".join(warnings)
    return plan


def edit_form(plan):
    settings = plan["after"]
    fields = dict(botid=plan["bot_id"], description=settings["description"])
    for checkbox, key in CHECKBOXES.items():
        if settings[key] is True:
            fields[checkbox] = "on"
    return fields


def verify(client, plan):
    html = client.require(plan["account_id"])
    if plan["action"] == "delete":
        bots = inventory(html)
        Controls(html).verify_list(bots)
        if any(row["bot_id"] == plan["bot_id"] for row in bots):
            raise Uncertain("本人列表中仍有该 Bot，删除结果待核实")
        # Disappearance from a partial or stale list cannot override a live detail page.
        detail = json.loads(versions.page("/mybots/detail/" + plan["bot_id"]))
        bot = detail.get("bot") or {}
        if (detail.get("success") is not True or bot.get("_id") != plan["bot_id"]
                or bot.get("deleted") is not True or bot.get("user", {}).get("_id") != plan["account_id"]):
            raise Uncertain("详情未能证实删除，请核实，勿重发")
        return dict(removed_from_list=True, deleted=True)
    actual = snapshot(html, plan["bot_id"], plan["account_id"])
    expected = {k: plan[k] for k in actual}
    expected["settings"] = plan["after"]
    if actual != expected:
        raise Uncertain("线上设置或版本与预期不符，请核对 Bot 详情")
    return dict(settings=actual["settings"])


def preview(path, plan):
    saved = dict(plan)
    if plan["confirmation_required"]:
        prefix = "delete" if plan["action"] == "delete" else "public"
        saved.update(confirmation=prefix + "-" + secrets.token_hex(8), expires_at=int(time.time()) + CONFIRM_SECONDS)
    save_state(path, saved, False)
    return dict(saved, dry_run=True, changed=False)


def check_confirmation(plan, confirmation):
    if plan["confirmation_required"]:
        code = plan.get("confirmation")
        expires = plan.get("expires_at", 0)
        if not code or not confirmation or code != confirmation or time.time() >= expires:
            raise ValueError("缺少有效确认码，请核对本次预览并单独确认")
    elif confirmation is not None:
        raise ValueError("此操作不应提供确认码")


def execute(args):
    value = requested_value(args)
    if args.confirmation is not None and not args.apply:
        raise ValueError("确认码只能在获准执行时与 --apply 账号ID 一起使用")
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            plan = state["plan"]
            if args.action == "edit" and (plan["field"] != args.field or plan["after"][FIELDS[args.field][0]] != value):
                raise ValueError("请使用原修改命令和 --reconcile 核对")
            if state["response_id"] not in (None, args.bot_id):
                raise Uncertain("回执与目标不符，请人工核对，勿重复执行")
            evidence = verify(client, plan)
            path.unlink()
            return dict(action=args.action, bot_id=args.bot_id, account_id=account, reconciled=True, **evidence)

        if not args.apply:
            plan = prepare(args, html, account, value)
            check_pending_create(path.parent, plan)
            return preview(path, plan)
        if not state or state["plan"]["action"] != args.action:
            raise ValueError("请先预览本次操作")
        try:
            plan = prepare(args, client.require(account), account, value)
            check_pending_create(path.parent, plan)
            saved = {k: v for k, v in state["plan"].items() if k not in ("confirmation", "expires_at")}
            if saved != plan:
                raise ValueError("预览目标、版本或设置已变化，请重新预览")
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
            # An observed change invalidates the preview even if the server later reverts.
            path.unlink()
            raise
        check_confirmation(state["plan"], args.confirmation)
        if not plan["change_required"]:
            path.unlink()
            return dict(plan, dry_run=False, changed=False)
        if args.action == "edit":
            endpoint, fields = "/mybots/modify", edit_form(plan)
        else:
            endpoint, fields = "/mybots/delete", {"botid": args.bot_id}
        # Check again just before a destructive or public submission.
        if plan["confirmation_required"]:
            try:
                latest = prepare(args, client.require(account), account, value)
                if latest != plan:
                    raise ValueError("提交前目标或设置已变化，请重新预览")
                check_confirmation(state["plan"], args.confirmation)
            except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
                path.unlink()
                raise
        save_state(path, plan, True)
        try:
            reply = post(client, endpoint, fields)
            if (reply.get("botid", args.bot_id) != args.bot_id
                    or reply.get("bot", {}).get("_id", args.bot_id) != args.bot_id):
                save_state(path, plan, True, "conflict")
                raise Uncertain("回执与目标不符")
            evidence = verify(client, plan)
        except Rejected:
            path.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
            raise Uncertain("结果待确认，请用原命令去掉确认码和 --apply 账号ID 并加 --reconcile，勿重试") from None
        path.unlink()
        return dict(action=args.action, bot_id=args.bot_id, account_id=account, dry_run=False, changed=True, **evidence)
