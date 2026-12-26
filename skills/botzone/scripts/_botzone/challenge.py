"""Preview, submit once and recover a single manual ladder challenge."""

import re
import secrets
import time

from . import ID, RateLimited, SITE, object_id, positive
from . import ladder_control, manual
from .forms import Rejected, post
from .errors import Problem, error_info
from .ladder_state import append, compatible, locked, records
from . import previews
from .matchlist import for_version, match_status, result_for, verify_replay
from .session import AuthRequired, Session, Uncertain
from .writes import Once, write_options


def arguments(commands):
    cmd = commands.add_parser(
        "challenge", allow_abbrev=False, help="Challenge one opponent by Bot ID or strategy (preview by default)",
        usage="%(prog)s BOT_ID TARGET [--apply ACCOUNT_ID] [--wait SECONDS]\n"
              "       %(prog)s BOT_ID --reconcile [--wait SECONDS]",
        description="TARGET is required for preview and submission. There is no default. "
                    "Ask for a target unless the user authorized you to choose. "
                    "If a scheduled task lacks a target, stop and report it."
                    " A strategy selects from the latest roster at submission. "
                    "To challenge only one approved opponent, preview and apply using that Bot ID.")
    cmd.add_argument("bot_id", type=object_id, metavar="BOT_ID", help="Your Bot ID")
    # Only recovery can omit the target. It must not select a new opponent.
    target = cmd.add_mutually_exclusive_group(required=True)
    manual.add_choice(target)
    write_options(cmd, reconcile_group=target)
    cmd.add_argument("--wait", type=positive, action=Once, metavar="SECONDS",
                     help="Seconds to wait after submission or during reconciliation (default 60, maximum 300)")
    return cmd


def select(client, args, listing):
    me = manual.target(client, args, listing, args.author_id)
    result = manual.select(manual.roster(client, me), args)
    result.pop("candidates")
    return result


def binding(args, result):
    me = result["bot"]
    return dict(action=args.action, account_id=me["author_id"], bot_id=me["bot_id"], game_id=me["game_id"],
                version_id=me["version_id"], version=me["version"], choice=args.choice,
                simple_io=me["simple_io"], persistent=me["persistent"], open_source=me["open_source"])


def verify(client, args, record):
    """Require the receipt ID, both versioned players, a finished replay and ranked evidence."""
    mid, me, opponent = record["match_id"], record["bot"], record["opponent"]
    found = [row for row in ladder_control.history_rows(client, args) if row["match_id"] == mid]
    ranked = bool(found)
    if len(found) > 1:
        raise ValueError("The receipt matches multiple ladder entries.")
    if ranked:
        # The authenticated table omits game and uses the replay link as the status cell.
        row = found[0]
        if row["status"] != "回放":
            return None
        if row.get("game_id", me["game_id"]) != me["game_id"]:
            raise ValueError("The ladder match is for a different game.")
        row.update(game=me["game"], status="finished", selfplay=False)
    else:
        row = next((r for r in for_version(me, 1)["matches"] if r["match_id"] == mid), None)
        if row is None or match_status(row["status"]) != "finished":
            return None
    players = row["players"]
    if len(players) != 2 or {p["bot_id"] for p in players} != {me["bot_id"], opponent["bot_id"]}:
        raise ValueError("The receipt does not match both Bots.")
    expected = {p["bot_id"]: p["author_id"] for p in (me, opponent)}
    if any("author_id" in p and p["author_id"] != expected[p["bot_id"]] for p in players):
        raise ValueError("The match owner differs from the challenge record.")
    proof = verify_replay(row, me)
    seat, = proof["seats"]
    other = proof["players"][1 - seat]
    if (proof["judge_error"] or players[1 - seat]["version"] != opponent["version"]
            or players[1 - seat]["name"] != opponent["name"] or players[1 - seat]["author"] != opponent["author"]
            or other["player_id"] not in (None, opponent["version_id"])
            or other["account_id"] not in (None, opponent["author_id"])):
        raise ValueError("The opponent version, account or final result does not match.")
    return dict(finished=True, ranked_confirmed=ranked, seat=seat, result=result_for(players, seat),
                scores=[p["score"] for p in players])


def follow(client, args, folder, record):
    if record["event"] in ("verified", "rejected"):
        return record
    if record["event"] == "sending":
        # No receipt. Even one new ranked game might be automatic.
        try:
            ids = ladder_control.recent(client, args)["match_ids"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return dict(record, event="uncertain", submitted=None, phase="verify", **error_info(exc),
                        warning="Could not confirm the receipt or ladder record. Check later with --reconcile. "
                                "Do not resubmit.")
        return dict(record, event="uncertain", submitted=None,
                    unconfirmed_ids=[mid for mid in ids if mid not in record["before"]],
                    warning="No verifiable receipt. Check the ladder history before starting another match.")
    deadline = time.monotonic() + args.wait
    result = record
    while True:
        try:
            confirmed = verify(client, args, record)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            return dict(result, phase="verify", **error_info(exc),
                        warning="Receipt saved, but verification failed or was rate limited. "
                                "Check later with --reconcile. Do not resubmit.")
        if confirmed:
            result = dict(record, **confirmed)
            if confirmed["ranked_confirmed"]:
                return transition(folder, result, "verified")
        if time.monotonic() + 5 > deadline:
            return result
        time.sleep(5)


def transition(folder, record, event, **changes):
    fields = {k: v for k, v in record.items() if k not in ("event", "utc")}
    try:
        return append(folder, event, **{**fields, **changes})
    except OSError:
        raise Uncertain("Could not save challenge progress. Check local records and online status. "
                        "Do not resubmit.") from None


def submit(client, args, path, original, listing):
    folder = path.parent
    if original["choice"] != args.choice:
        raise ValueError("The opponent selection differs from the preview. Preview again.")
    journal = records(folder)
    if original["request_id"] in journal:
        raise Uncertain("This challenge is already recorded. Do not resubmit.")
    before = ladder_control.recent(client, args)["match_ids"]
    # Check both sides on each read. A strategy can select a different eligible Bot.
    versions = {original["opponent_id"]: original["opponent_version_id"]}
    for attempt in range(2):
        result = select(client, args, listing if attempt == 0 else client.require(args.author_id))
        if any(original[k] != v for k, v in binding(args, result).items()):
            raise ValueError("The account, game, Bot or version differs from the preview. Preview again.")
        opponent = result["selected"]
        if not opponent:
            return dict(result, dry_run=False, ready=False, submitted=False, event="not_submitted")
        if versions.setdefault(opponent["bot_id"], opponent["version_id"]) != opponent["version_id"]:
            raise ValueError("The opponent's version has changed. Preview again.")
    me = result["bot"]
    request = dict(request_id=original["request_id"], bot=me, opponent=opponent,
                   strategy=args.strategy, before=before)
    previews.invalidate(path)
    record = transition(folder, request, "sending")
    try:
        reply = post(client, manual.form_path(me), {me["bot_id"]: "true", opponent["bot_id"]: "true"})
    except Rejected:
        return transition(folder, record, "rejected", submitted=False)
    except (RateLimited, AuthRequired) as exc:
        raise Uncertain("Pause requests. Resume with --reconcile to verify the result. Do not resubmit.", **error_info(exc),
                        next_command=["ladder.py", "challenge", args.bot_id, "--reconcile"]) from None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = follow(client, args, folder, record)
        if "error_code" not in result:
            result.update(phase="submit", **error_info(exc))
        return result
    mid = reply.get("matchid")
    if (not isinstance(mid, str) or not re.fullmatch(ID, mid) or mid in before
            or any(r.get("match_id") == mid for r in journal.values())):
        return dict(follow(client, args, folder, record), receipt_invalid=True)
    receipt = transition(folder, record, "submitted", submitted=True, match_id=mid,
                         source=SITE + "/match/" + mid, ranked_confirmed=False)
    return follow(client, args, folder, receipt)


def validate(args):
    if args.wait and (args.wait > 300 or not (args.apply or args.reconcile)):
        raise ValueError("Use --wait only with --apply or --reconcile, up to 300 seconds.")
    args.wait = args.wait or 60


def execute(args):
    client = Session()
    with locked(client, args) as (account, listing, path, original, slot):
        args.author_id = account
        if args.reconcile:
            result = follow(client, args, path.parent, original)
        elif args.apply:
            result = submit(client, args, path, original, listing)
        else:
            result = select(client, args, listing)
            chosen = result["selected"]
            if chosen:
                plan = binding(args, result)
                plan.update(request_id=secrets.token_hex(16), opponent_id=chosen["bot_id"],
                            opponent_version_id=chosen["version_id"])
                slot.save(plan, compatible=compatible)
            return dict(result, account_id=account, kind="manual_challenge", dry_run=True,
                        submitted=False, ready=bool(chosen))
        result = {k: v for k, v in result.items() if k not in ("before", "request_id")}
        result.update(action="challenge", account_id=account, bot_id=args.bot_id)
        if result.get("event") in ("uncertain", "submitted"):
            result.setdefault("error_code", "WRITE_UNKNOWN")
            result.setdefault("phase", "verify")
            result.update(status="pending", next_command=["ladder.py", "challenge", args.bot_id, "--reconcile"])
            raise Uncertain("Challenge outcome unknown. Verify later with --reconcile only. Do not resubmit.", **result)
        if result.get("event") == "rejected":
            raise Problem("Botzone explicitly rejected this challenge.", status="rejected",
                          error_code="REJECTED", phase="submit", **result)
        return result
