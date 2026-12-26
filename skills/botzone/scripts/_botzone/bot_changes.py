"""Preview one setting change or deletion of an owned Bot, then verify the result."""

import hashlib
import json
import secrets
import time

from . import object_id, previews, session, versions
from .bots import check_listing, inventory
from .bot_write import check_target, check_visibility, locked_target, record_problem, recovery_command
from .errors import error_info
from .writes import persist, save_pending, write_options
from .forms import Rejected, bot_switches, post
from .bot_receipt import conflict, receipt
from .bot_forms import FIELDS, Controls, matching, setting_value
from .session import Uncertain
from .versions import public_bot

CONFIRM_SECONDS = 600


def arguments(sub):
    for action, label in (("edit", "Change one setting on your Bot without publishing a version"),
                          ("delete", "Delete your Bot and all its versions")):
        cmd = sub.add_parser(action, help=label + " (preview by default)", allow_abbrev=False,
                             description=label + ". Preview first. Get separate approval to delete a Bot or "
                                                 "submit a form with public source selected, even if the source "
                                                 "is already public.")
        cmd.add_argument("bot_id", type=object_id, help="Full ID of your Bot")
        if action == "edit":
            cmd.add_argument("field", choices=FIELDS)
            cmd.add_argument("value", help="Description, on/off, simple/json or public/private. "
                                           "Runtime and protocol changes affect all versions.")
        cmd.add_argument("confirmation", nargs="?",
                         help="Confirmation code from the approved deletion or public-source preview. "
                              "Valid for 10 minutes.")
        write_options(cmd)


def snapshot(html, bot_id, account, *, expect_private=False):
    bots = inventory(html)
    rows = [b for b in bots if b["bot_id"] == bot_id]
    if len(rows) != 1:
        raise ValueError("Could not identify a unique Bot in your account.")
    row = rows[0]
    check_visibility(row, expect_private)
    live = public_bot(bot_id, include_history=True)
    if live["author_id"] != account or live["bot_id"] != bot_id or live["deleted"] is not False:
        raise ValueError("The Bot, owner or deletion status does not match.")
    check_visibility(live, expect_private)
    if matching(bots, live["game_id"], live["name"]) != [bot_id]:
        raise ValueError("Check for duplicate Bot names in this game and verify the target.")
    check_listing(bots, live)
    for name in ("name", "game_id", "description", "version", "open_source", "simple_io", "persistent"):
        if row[name] is None or row[name] != live[name]:
            raise ValueError("Your Bot list and version details disagree or omit settings. Stopped.")
    settings = {key: live[key] for key in FIELDS.values()}
    return dict(account_id=account, bot_id=bot_id, name=live["name"], game=live["game"], game_id=live["game_id"],
                version_id=live["version_id"], version_count=live["version"] + 1, ranked=live["ranked"],
                 version_ids=[entry[0] for entry in live["history"]],
                history_sha256=hashlib.sha256(json.dumps(live["history"]).encode()).hexdigest(),
                latest_disabled=live["disabled"], language=live["latest_extension"], settings=settings)


def validate(args):
    if args.confirmation is not None and not args.apply:
        raise ValueError("Use a confirmation code only with an authorized --apply ACCOUNT_ID.")
    args.value = None if args.action == "delete" else setting_value(args.field, args.value)


def prepare(args, html, account, value):
    current = snapshot(html, args.bot_id, account)
    controls = Controls(html)
    if args.action == "delete":
        controls.verify_list(inventory(html))
        if args.bot_id not in controls.removable:
            raise ValueError("Could not find the Bot deletion control.")
        return dict(current, action="delete", change_required=True, confirmation_required=True,
                    warning="This will delete the entire Bot and all its versions. Recovery is not guaranteed. "
                            "Confirm deletion separately.")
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
        warnings.append("Runtime and protocol changes take effect immediately for all versions.")
    if sends_public:
        if before["open_source"]:
            warnings.append("Submitting this form keeps the source public. "
                            "If another client makes it private, this could expose it again. "
                            "Obtain separate approval to make the source public.")
        else:
            warnings.append("This will make private source code visible to everyone. Obtain separate approval. "
                            "Making it private again cannot recall existing copies.")
    if warnings:
        if sends_public:
            warnings.append("Do not edit settings or publish a version from another client at the same time.")
        plan["warning"] = " ".join(warnings)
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
            raise Uncertain("The Bot is still listed in your account. Deletion is unconfirmed.")
        # Disappearance from a partial or stale list cannot override a live detail page.
        detail = json.loads(versions.page("/mybots/detail/" + plan["bot_id"]))
        bot = detail.get("bot") or {}
        if (detail.get("success") is not True or bot.get("_id") != plan["bot_id"]
                or bot.get("deleted") is not True or bot.get("user", {}).get("_id") != plan["account_id"]):
            raise Uncertain("The details do not confirm deletion. Check the result manually. Do not resubmit.")
        if "versions" in bot and receipt({"bot": {"versions": bot["versions"]}}, plan).get("receipt_conflict"):
            raise Uncertain("The deleted Bot's version history differs from the preview. "
                            "Check for versions missing from your backup.",
                            status="conflict", phase="verify", error_code="TARGET_CONFLICT")
        return dict(removed_from_list=True, deleted=True)
    actual = snapshot(html, plan["bot_id"], plan["account_id"], expect_private=not plan["after"]["open_source"])
    expected = {k: plan[k] for k in actual}
    expected["settings"] = plan["after"]
    if actual != expected:
        differences = {k: dict(expected=v, actual=actual["settings"][k]) for k, v in plan["after"].items()
                       if actual["settings"][k] != v}
        code = "SETTINGS_MISMATCH" if dict(actual, settings=plan["after"]) == expected else "TARGET_CONFLICT"
        raise Uncertain("The saved settings or version differ from the plan. Check the Bot details.", phase="verify",
                        error_code=code,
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
            raise ValueError("A valid confirmation code is required. Review this preview and obtain separate approval.")
    elif confirmation is not None:
        raise ValueError("This operation does not accept a confirmation code.")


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
            raise Uncertain("The receipt does not match the target. Check it manually.", status="conflict",
                            error_code="TARGET_CONFLICT")
        phase = "verify"
        evidence = verify(client, plan, html)
    except Rejected:
        if phase == "submit":
            path.unlink()
        raise
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
        failure = exc if isinstance(exc, Uncertain) else Uncertain(
            "The result is unconfirmed. Follow next_command to verify it. Do not retry.", **error_info(exc))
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
    value = args.value
    client = session.Session()
    with locked_target(client, args) as (account, path, state, html):
        if args.reconcile:
            plan = state["plan"]
            if args.action == "edit" and (plan["field"] != args.field or plan["after"][FIELDS[args.field]] != value):
                raise ValueError("Use the original edit command with --reconcile.")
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
            raise ValueError("The target, version or settings have changed. Preview again.")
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
                raise ValueError("The target or settings changed before submission. Preview again.")
            check_confirmation(saved, args.confirmation)
        previews.invalidate(path)
        submitted = save_pending(path, plan, status="pending", phase="submit")
        evidence = complete_change(client, path, submitted, submission=(endpoint, fields))
        return dict(action=args.action, bot_id=args.bot_id, account_id=account, dry_run=False, changed=True, **evidence)
