"""Use fresh, independent evidence for a release. Recovery never uploads source."""

import secrets
import time

from . import previews, timestamp
from .bot_changes import CONFIRM_SECONDS, edit_form
from .bot_receipt import conflict, receipt
from .bot_forms import Controls, matching
from .bot_write import check_target, check_visibility, record_problem, recovery_command
from .bots import check_listing, download, inventory
from .errors import error_info
from .forms import Rejected, post
from .session import Uncertain
from .versions import public_bot
from .writes import persist

SWITCHES = ("simple_io", "persistent", "open_source")
RUNTIME = {"simple_io", "persistent"}


def facts(state):
    plan = state["plan"]
    fields = ("version_id", "created", "source_verified", "settings_verified", "differences",
              "previous_differences", "repairable", "repair_status", "acknowledged")
    return dict(action=plan["action"], operation_id=state["operation_id"], account_id=plan["account_id"],
                bot_id=state.get("observed_id") or plan["bot_id"] or state.get("response_id"),
                **{k: state[k] for k in fields if k in state})


def uncertain(path, state, cause, phase):
    """Keep transport failures distinct from an explicit rejection of a write."""
    details = error_info(cause)
    code = details["error_code"]
    previews.invalidate(path)
    record_problem(path, state, "pending", code, phase)
    message = "The submission is unconfirmed. Check it with --reconcile. Do not resubmit."
    if code == "RATE_LIMITED":
        message = "Botzone is rate limiting requests. Pause and verify later with --reconcile. Do not resubmit."
    raise Uncertain(message, **details, phase=phase, next_command=recovery_command(state),
                    **facts(state)) from None


def stop(path, state, code, message, *, status="conflict", repairable=False):
    if not repairable:
        previews.invalidate(path)
    record_problem(path, state, status, code, "verify", repairable=repairable)
    command = ["bot.py", "repair", state["operation_id"]] if repairable else recovery_command(state)
    message = message.rstrip(".") + ". Check the original submission record. Do not resubmit."
    raise Uncertain(message, error_code=code, phase="verify",
                    status=status, next_command=command, **facts(state))


def observe(client, html, path, state):
    plan = state["plan"]
    problem = conflict(state)
    if problem:
        stop(path, state, *problem)
    if html is None:
        html = client.require(plan["account_id"])
    bots = inventory(html)
    matches = matching(bots, plan["game_id"], plan["name"])
    if not matches:
        stop(path, state, "WRITE_UNKNOWN", "The target does not yet appear in your Bot list", status="pending")
    ids = (plan["bot_id"], state.get("response_id"), state.get("observed_id"))
    if len(matches) != 1 or any(value and matches[0] != value for value in ids):
        stop(path, state, "TARGET_CONFLICT", "Could not identify a unique submission target")
    bot = matches[0]
    row, = [item for item in bots if item["bot_id"] == bot]
    check_visibility(row, not plan["open_source"])
    live = public_bot(bot, include_history=True)
    if live["bot_id"] != bot or live["author_id"] != plan["account_id"]:
        stop(path, state, "TARGET_CONFLICT", "The Bot or its owner does not match")
    check_visibility(live, not plan["open_source"])
    expected = dict(name=plan["name"], game_id=plan["game_id"], version=plan["expected_version"],
                    latest_extension=plan["language"])
    if any(live[k] != value for k, value in expected.items()):
        stop(path, state, "TARGET_CONFLICT", "The account, game, name, language or version does not match")
    version = live["version_id"]
    base = plan["base_version_id"]
    if ((base and (len(live["history"]) < 2 or live["history"][-2][0] != base))
            or version == base or state.get("version_id", version) != version):
        stop(path, state, "TARGET_CONFLICT", "The original or new version ID has changed")
    state.update(observed_id=bot, version_id=version, created=True)
    persist(path, state)
    expected_settings = {k: plan[k] for k in (*SWITCHES, "description")}
    differences = {k: dict(expected=v, actual=live[k]) for k, v in expected_settings.items() if v != live[k]}
    state.pop("previous_differences", None)
    state.update(differences=differences, settings_verified=not differences)
    if any(row[k] != live[k] for k in ("version", "name", "description", *SWITCHES)):
        state.update(settings_verified=False)
        stop(path, state, "LISTING_MISMATCH", "Your Bot list and the details disagree. Could not verify the settings",
             status="pending")
    check_listing(bots, live)
    _, evidence = download(live, live, True, client=client)
    state["source_verified"] = evidence["sha256"] == plan["sha256"]
    if not state["source_verified"]:
        stop(path, state, "SOURCE_MISMATCH", "The remote source digest differs from the submitted digest")
    return live


def verify_release(client, path, state, html=None, *, repair=False):
    """Return live details only. The caller decides when to finalize the journal."""
    prior_differences = state.get("differences")
    if prior_differences:
        state["previous_differences"] = prior_differences
    for key in ("created", "source_verified", "settings_verified", "differences", "repairable"):
        state.pop(key, None)
    try:
        live = observe(client, html, path, state)
    except Uncertain as exc:
        if "operation_id" in exc.details:
            raise
        if exc.details["error_code"] == "VISIBILITY_CONFLICT":
            state.pop("previous_differences", None)
            state.update(observed_id=exc.details["bot_id"], settings_verified=False,
                         differences=exc.details["differences"])
            stop(path, state, "VISIBILITY_CONFLICT", str(exc))
        uncertain(path, state, exc, "verify")
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        uncertain(path, state, exc, "verify")
    plan = state["plan"]
    if state["differences"]:
        safe = (plan["action"] == "create" and set(state["differences"]) <= RUNTIME
                and state.get("repair_status") not in ("sending", "submitted")
                and live["disabled"] is False and not live["ranked"])
        if prior_differences != state["differences"]:
            previews.invalidate(path)
        if not repair or not safe:
            stop(path, state, "SETTINGS_MISMATCH", "The Bot and source are verified, but the runtime settings "
                                                   "differ from the plan",
                 status="partial", repairable=safe)
        # Preserve the fresh evidence even if a stale authorization stops the next step.
        record_problem(path, state, "partial", "SETTINGS_MISMATCH", "verify", repairable=True)
    return live


def confirm(client, path, state, html=None):
    live = verify_release(client, path, state, html)
    return finish_verified(path, state, live)


def finish_verified(path, state, live):
    plan = state["plan"]
    if state.get("repair_status") in ("sending", "submitted"):
        state["repair_status"] = "verified"
    receipt = dict(facts(state), status="verified", game_id=plan["game_id"], compilation="unknown", runtime="unknown",
                   version=live["version"], sha256=plan["sha256"], bytes=plan["bytes"], dry_run=False,
                   settings={k: live[k] for k in SWITCHES}, verified_at=timestamp())
    previews.invalidate(path)
    path.unlink()
    return receipt


def repair_plan(html, path, state, live):
    plan = state["plan"]
    check_target(path.parent, plan, original=path, bot_id=live["bot_id"])
    Controls(html).verify_edit(html, plan["game_id"], plan["simple_io"])
    before = {k: live[k] for k in (*SWITCHES, "description")}
    after = dict(before, simple_io=plan["simple_io"], persistent=plan["persistent"])
    return dict(bot_id=live["bot_id"], version_id=live["version_id"], name=live["name"], game=live["game"],
                game_id=live["game_id"], settings=before, after=after, confirmation_required=after["open_source"])


def repair(client, args, path, state, html):
    slot = previews.Preview(path, state["plan"]["account_id"], "repair", args.operation_id)
    previous = None
    if not args.apply:
        slot.begin()
    elif state.get("repair_status") not in ("sending", "submitted"):
        previous = slot.take(args.confirmation)
    state["repairable"] = False
    persist(path, state)
    live = verify_release(client, path, state, html, repair=True)
    if not state["differences"]:
        return dict(finish_verified(path, state, live), reconciled=True, changed=False)
    current = repair_plan(html, path, state, live)
    if not args.apply:
        warning = "Restore the planned runtime settings for all versions."
        if current["confirmation_required"]:
            current.update(confirmation="public-" + secrets.token_hex(8), expires_at=time.time() + CONFIRM_SECONDS)
            warning += (" This keeps the source public and could expose it again. "
                        "Obtain separate approval for public access.")
        slot.save(current)
        return {**facts(state), **current, "action": "repair", "dry_run": True, "status": "preview", "warning": warning}
    if previous is None or previews.stable(previous) != current:
        raise ValueError("The remote differences have changed. Review them and preview again.")
    if current["confirmation_required"]:
        latest = client.require(args.apply)
        checked = verify_release(client, path, state, latest, repair=True)
        if not state["differences"]:
            return dict(finish_verified(path, state, checked), reconciled=True, changed=False)
        if repair_plan(latest, path, state, checked) != current or time.time() >= previous["expires_at"]:
            raise ValueError("Approval to make the source public has expired. Preview and confirm again.")
    previews.invalidate(path)
    state.update(repair_status="sending", repairable=False, status="pending", phase="repair")
    persist(path, state)
    try:
        reply = post(client, "/mybots/modify", edit_form(current))
        target = dict(state["plan"], bot_id=current["bot_id"], version_id=current["version_id"])
        state.update(receipt(reply, target))
        state["repair_status"] = "submitted"
        persist(path, state)
    except Rejected:
        state["repair_status"] = "rejected"
        persist(path, state)
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        uncertain(path, state, exc, "repair")
    return dict(confirm(client, path, state), repaired=True, changed=True)
