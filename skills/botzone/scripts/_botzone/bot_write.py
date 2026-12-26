"""Coordinate Bot writes with outstanding operations in the same account."""

from contextlib import contextmanager

from . import ladder_state
from .bot_forms import setting_argument
from .bot_receipt import conflict
from .session import Uncertain
from .writes import bot_directory, creation_key, ensure_available, exclusive, load_bot, pending_bots, persist


def recovery_command(state):
    plan = state["plan"]
    action = plan["action"]
    if action in ("create", "publish"):
        return ["bot.py", "repair", state["operation_id"], "--reconcile"]
    command = ["bot.py", action, plan["bot_id"]]
    if action == "edit":
        field = plan["field"]
        value = setting_argument(field, plan["after"])
        if value.startswith("-"):
            return ["bot.py", action, "--reconcile", plan["bot_id"], field, "--", value]
        command.extend([field, value])
    return command + ["--reconcile"]


def check_visibility(record, expect_private):
    """Warn on either verified source of information, even if the other is unavailable."""
    if expect_private and record["open_source"] is True:
        raise Uncertain("The plan requires private source, but the list or details show public access. "
                        "Verify visibility immediately.",
                        error_code="VISIBILITY_CONFLICT",
                        status="conflict", bot_id=record["bot_id"], settings_verified=False,
                        differences={"open_source": dict(expected=False, actual=True)})


def record_problem(path, state, status, code, phase, *, repairable=False, **evidence):
    """Keep the same verified facts for the caller, pending queries and a later handoff."""
    state.update(status=status, error_code=code, phase=phase, repairable=repairable, **evidence)
    persist(path, state)


def check_ladder(account, bot_id):
    folder = ladder_state.directory(account)  # Also reject temporary profiles before a create.
    if not bot_id:
        return
    pending = ladder_state.unresolved(folder, account)
    if pending and pending[1] == bot_id:
        action = pending[0]
        raise Uncertain(f"This Bot has an unconfirmed ladder operation. Run ladder.py {action} {bot_id} --reconcile.",
                        error_code="PENDING_OPERATION", phase="preflight",
                        next_command=["ladder.py", action, bot_id, "--reconcile"])


def check_target(folder, plan, *, original=None, bot_id=None):
    account = plan["account_id"]
    target = bot_id or plan["bot_id"]
    ensure_available(folder, account, target, plan["game_id"], plan["name"], original=original)
    check_ladder(account, target)


def pending(client):
    """Summarize outstanding actions without disclosing credentials, source or confirmation codes."""
    account = client.identity()["account_id"]
    folder = bot_directory(account)
    results = []
    with exclusive(folder):
        for _, state in pending_bots(folder, account):
            plan = state["plan"]
            row = dict(action=plan["action"],
                       bot_id=plan["bot_id"] or state.get("observed_id") or state.get("response_id"),
                       game_id=plan["game_id"], game=plan.get("game"), name=plan["name"],
                       status=state.get("status", "pending"),
                       next_command=recovery_command(state))
            for key in ("operation_id", "differences", "previous_differences", "repairable", "repair_status",
                        "version_id", "source_verified", "settings_verified", "error_code", "phase"):
                if key in state:
                    row[key] = state[key]
            # A process can stop after persisting a receipt but before verifying it.
            problem = conflict(state)
            if problem:
                row.update(status="conflict", error_code=problem[0], repairable=False)
            elif row.get("repairable"):
                row["next_command"] = ["bot.py", "repair", row["operation_id"]]
            results.append(row)
        ladder = ladder_state.unresolved(ladder_state.directory(account), account)
        if ladder:
            action, bot_id, record = ladder
            results.append(dict(action=action, bot_id=bot_id, status="conflict" if record.get("conflict") else "pending",
                                next_command=["ladder.py", action, bot_id, "--reconcile"]))
    return dict(account_id=account, action="pending", operations=results)


@contextmanager
def locked_target(client, args):
    """Verify the account before touching a preview. All writers share this account lock."""
    html = None if args.apply else client.html("/mybots")
    account = args.apply or client.identity(html)["account_id"]
    folder = bot_directory(account)
    with exclusive(folder):
        if args.apply:
            html = client.require(account)
        if args.action == "repair":
            found = [(p, s) for p, s in pending_bots(folder, account) if s.get("operation_id") == args.operation_id]
            if len(found) != 1 or found[0][1]["plan"]["action"] not in ("create", "publish"):
                raise ValueError("No matching submission found for the current account. Check bot.py pending.")
            path, state = found[0]
        else:
            key = creation_key(args.game, args.name) if args.action == "create" else args.bot_id
            path = folder / (key + ".json")
            state = load_bot(path, account)
            if state:
                plan = state["plan"]
                if (not args.reconcile or plan["action"] != args.action
                        or plan["bot_id"] != getattr(args, "bot_id", None)):
                    raise Uncertain("This target has a pending operation. Check it with the original command and "
                                    "--reconcile. Do not repeat it.",
                                    error_code="PENDING_OPERATION", phase="preflight",
                                    next_command=recovery_command(state))
            elif args.reconcile:
                raise ValueError("No pending operation for this account and target. "
                                 "Check the original environment, account and target.")
        yield account, path, state, html
