"""Preview one setting change or deletion of an owned Bot, then verify the result."""

import hashlib
import json
import secrets
import time

from . import object_id, previews, session, versions
from .bots import check_listing, inventory
from .bot_write import check_target, locked_target, record_problem, recovery_command
from .errors import error_info
from .writes import persist, save_state, write_options
from .forms import Rejected, bot_switches, post
from .bot_receipt import conflict, receipt
from .bot_forms import FIELDS, Controls, matching, setting_value
from .session import Uncertain
from .versions import public_bot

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


def snapshot(html, bot_id, account, *, expect_private=False):
    bots = inventory(html)
    rows = [b for b in bots if b["bot_id"] == bot_id]
    if len(rows) != 1:
        raise ValueError("无法在当前账号列表中唯一确认目标 Bot")
    row = rows[0]
    live = public_bot(bot_id, include_history=True)
    if live["author_id"] != account or live["bot_id"] != bot_id or live["deleted"] is not False:
        raise ValueError("目标、作者或删除状态不符")
    if expect_private and (live["open_source"] or row["open_source"]):
        raise Uncertain("原计划闭源，列表或详情显示公开，请立即人工核实", error_code="VISIBILITY_CONFLICT",
                        status="conflict", differences={"open_source": dict(expected=False, actual=True)},
                        settings_verified=False)
    if matching(bots, live["game_id"], live["name"]) != [bot_id]:
        raise ValueError("同一游戏存在重名 Bot 或目标不一致，请先核实")
    check_listing(bots, live)
    for name in ("name", "game_id", "description", "version", "open_source", "simple_io", "persistent"):
        if row[name] is None or row[name] != live[name]:
            raise ValueError("本人列表与版本详情不一致或设置缺失，已停止")
    settings = {key: live[key] for key in FIELDS.values()}
    return dict(account_id=account, bot_id=bot_id, name=live["name"], game=live["game"], game_id=live["game_id"],
                version_id=live["version_id"], version_count=live["version"] + 1, ranked=live["ranked"],
                 version_ids=[entry[0] for entry in live["history"]],
                history_sha256=hashlib.sha256(json.dumps(live["history"]).encode()).hexdigest(),
                latest_disabled=live["disabled"], language=live["latest_extension"], settings=settings)


def requested_value(args):
    return None if args.action == "delete" else setting_value(args.field, args.value)


def prepare(args, html, account, value):
    current = snapshot(html, args.bot_id, account)
    controls = Controls(html)
    if args.action == "delete":
        controls.verify_list(inventory(html))
        if args.bot_id not in controls.removable:
            raise ValueError("无法识别删除 Bot 控件")
        return dict(current, action="delete", change_required=True, confirmation_required=True,
                    warning="将删除整个 Bot，涉及全部历史版本。无法保证恢复，请单独确认。")
    key = FIELDS[args.field]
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
    fields.update(bot_switches(settings))
    return fields


def verify(client, plan, html=None):
    if html is None:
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
        if "versions" in bot and receipt({"bot": {"versions": bot["versions"]}}, plan).get("receipt_conflict"):
            raise Uncertain("删除详情的历史版本与预览不一致，可能存在未备份版本，请人工核实",
                            status="conflict", phase="verify", error_code="TARGET_CONFLICT")
        return dict(removed_from_list=True, deleted=True)
    actual = snapshot(html, plan["bot_id"], plan["account_id"], expect_private=not plan["after"]["open_source"])
    if "version_ids" not in plan:  # Pending edits saved by older installations.
        actual.pop("version_ids", None)
    expected = {k: plan[k] for k in actual}
    expected["settings"] = plan["after"]
    if actual != expected:
        differences = {k: dict(expected=v, actual=actual["settings"][k]) for k, v in plan["after"].items()
                       if actual["settings"][k] != v}
        code = "SETTINGS_MISMATCH" if dict(actual, settings=plan["after"]) == expected else "TARGET_CONFLICT"
        raise Uncertain("线上设置或版本与预期不符，请核对 Bot 详情", phase="verify", error_code=code,
                        status="partial" if code == "SETTINGS_MISMATCH" else "conflict",
                        differences=differences, repairable=False, settings_verified=False)
    return dict(settings=actual["settings"])


def preview(slot, plan):
    saved = dict(plan)
    if plan["confirmation_required"]:
        prefix = "delete" if plan["action"] == "delete" else "public"
        saved.update(confirmation=prefix + "-" + secrets.token_hex(8), expires_at=int(time.time()) + CONFIRM_SECONDS)
    slot.save(saved)
    return dict(saved, dry_run=True, changed=False)


def check_confirmation(plan, confirmation):
    if plan["confirmation_required"]:
        code = plan.get("confirmation")
        expires = plan.get("expires_at", 0)
        if not code or not confirmation or code != confirmation or time.time() >= expires:
            raise ValueError("缺少有效确认码，请核对本次预览并单独确认")
    elif confirmation is not None:
        raise ValueError("此操作不应提供确认码")


def complete_change(client, path, state, *, html=None, submission=None):
    """A read-only handoff checks exactly the same evidence as the initial submit."""
    plan = state["plan"]
    phase = "submit" if submission else "verify"
    try:
        if submission:
            reply = post(client, *submission)
            state.update(receipt(reply, plan))
            persist(path, state)
        problem = conflict(state)
        if problem:
            code, message = problem
            raise Uncertain(message, status="conflict", error_code=code)
        if state.get("response_id") not in (None, plan["bot_id"]):
            raise Uncertain("回执与目标不符，请人工核实", status="conflict", error_code="TARGET_CONFLICT")
        phase = "verify"
        evidence = verify(client, plan, html)
    except Rejected:
        if phase == "submit":
            path.unlink()
        raise
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
        failure = exc if isinstance(exc, Uncertain) else Uncertain(
            "结果待确认，请按 next_command 回查，勿重试", **error_info(exc))
        info = failure.details
        previous = state.pop("differences", None) or state.pop("previous_differences", None)
        state.pop("settings_verified", None)
        if previous and "differences" not in info:
            info["previous_differences"] = previous
        facts = {k: info[k] for k in ("differences", "previous_differences", "settings_verified") if k in info}
        record_problem(path, state, info["status"], info["error_code"], phase, **facts)
        info.update(action=plan["action"], bot_id=plan["bot_id"], account_id=plan["account_id"],
                    phase=phase, repairable=False, next_command=recovery_command(state))
        raise failure from None
    path.unlink()
    return evidence


def execute(args):
    value = requested_value(args)
    if args.confirmation is not None and not args.apply:
        raise ValueError("确认码只能在获准执行时与 --apply 账号ID 一起使用")
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            plan = state["plan"]
            if args.action == "edit" and (plan["field"] != args.field or plan["after"][FIELDS[args.field]] != value):
                raise ValueError("请使用原修改命令和 --reconcile 核对")
            evidence = complete_change(client, path, state, html=html)
            return dict(action=args.action, bot_id=args.bot_id, account_id=account, reconciled=True, **evidence)

        slot = previews.Preview(path, account, args.action, getattr(args, "field", None), value)
        if not args.apply:
            slot.begin()
            plan = prepare(args, html, account, value)
            check_target(path.parent, plan)
            return preview(slot, plan)
        saved = slot.take(args.confirmation)
        plan = prepare(args, html, account, value)
        check_target(path.parent, plan)
        if previews.stable(saved) != plan:
            raise ValueError("预览目标、版本或设置已变化，请重新预览")
        check_confirmation(saved, args.confirmation)
        if not plan["change_required"]:
            return dict(plan, dry_run=False, changed=False)
        if args.action == "edit":
            endpoint, fields = "/mybots/modify", edit_form(plan)
        else:
            endpoint, fields = "/mybots/delete", {"botid": args.bot_id}
        # Check again just before a destructive or public submission.
        if plan["confirmation_required"]:
            latest = prepare(args, client.require(account), account, value)
            if latest != plan:
                raise ValueError("提交前目标或设置已变化，请重新预览")
            check_confirmation(saved, args.confirmation)
        previews.invalidate(path)
        submitted = save_state(path, plan, True, status="pending", phase="submit")
        evidence = complete_change(client, path, submitted, submission=(endpoint, fields))
        return dict(action=args.action, bot_id=args.bot_id, account_id=account, dry_run=False, changed=True, **evidence)
