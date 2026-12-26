"""Manage version-bound ladder membership and read the owner's recent ranked matches."""

import json

from . import SITE, object_id, timestamp
from .bot_receipt import receipt
from .bots import check_listing, inventory
from .forms import Rejected, post
from .errors import error_info
from .ladder_state import compatible, locked
from . import previews
from .leaderboard import status
from .matchlist import MatchTable, result_for
from .session import Session, Uncertain
from .versions import public_bot
from .writes import save_pending, write_options


def arguments(commands):
    for action, label in (("join", "Join the ladder"),
                          ("leave", "Leave the ladder"),
                          ("history", "Show recent ladder matches for your Bot")):
        note = (". Only available for the current account." if action == "history"
                else ". Preview by default. Changing ladder status may reset your score.")
        cmd = commands.add_parser(action, allow_abbrev=False, help=label, description=label + note)
        cmd.add_argument("bot_id", type=object_id, metavar="BOT_ID")
        if action != "history":
            write_options(cmd)
            cmd.add_argument("--accept-score-reset", action="store_true",
                             help="Confirm that you accept a possible score reset when changing ladder status")


def owned(listing, bot_id):
    bots = inventory(listing)
    if sum(b["bot_id"] == bot_id for b in bots) != 1:
        raise ValueError("Could not verify the target Bot in your account.")
    return bots


def history_table(client, args):
    if getattr(args, "author_id", None):
        account = args.author_id
        listing = client.require(account)
    else:
        listing = client.html("/mybots")
        account = client.identity(listing)["account_id"]
    bots = owned(listing, args.bot_id)
    game = next(b["game_id"] for b in bots if b["bot_id"] == args.bot_id)
    data = json.loads(client.fetch("/mybots/detail/" + args.bot_id)[0])
    bot = data.get("bot") or {}
    if (data.get("success") is not True or bot.get("_id") != args.bot_id
            or (bot.get("user") or {}).get("_id") != account or not isinstance(data.get("table"), str)):
        raise ValueError("Could not load your ladder history. Check your login.")
    if (bot.get("game") or {}).get("_id", game) != game:
        raise ValueError("Your Bot list and match history show different games.")
    return data["table"], game, account


def history_rows(client, args):
    table, game, account = history_table(client, args)
    parser = MatchTable(ladder=True)
    parser.feed(table)
    parser.close()
    if (table.strip() and not parser.rows) or parser.row is not None:
        raise ValueError("Unexpected ladder history table format.")
    for row in parser.rows:
        if row.get("game_id", game) != game:
            raise ValueError("The ladder match is for a different game.")
        for player in row["players"]:
            if player["bot_id"] == args.bot_id and player.get("author_id", account) != account:
                raise ValueError("The account in the ladder match does not match yours.")
    return parser.rows


def recent(client, args):
    matches = {}
    for row in history_rows(client, args):
        players = row["players"]
        seats = [p["seat"] for p in players if p["bot_id"] == args.bot_id]
        if players and len(seats) != 1:
            raise ValueError("Could not uniquely identify your Bot in the ladder match.")
        seat = seats[0] if seats else None
        finished = row["status"] == "回放"
        row.update(seat=seat, result=result_for(players, seat) if finished and seats else None)
        mid = row["match_id"]
        if mid in matches and matches[mid] != row:
            raise ValueError("Conflicting ladder records for the same match.")
        matches[mid] = row
    return dict(bot_id=args.bot_id, source=SITE + "/mybots/detail/" + args.bot_id, fetched_at=timestamp(),
                scope="recent", match_ids=list(matches), matches=list(matches.values()))


def inspect(listing, args):
    bots = owned(listing, args.bot_id)
    info = status(args.bot_id)
    if info["author_id"] != args.author_id or info["bot_id"] != args.bot_id:
        raise ValueError("The owner or Bot does not match. Ladder status was not changed.")
    check_listing(bots, info)
    if info["ranked"] and not info["latest_on_ladder"]:
        raise ValueError("The ranked version differs from the latest version. Check with status first.")
    if args.action == "join" and not info["ranked"]:
        if info["disabled"] is not False:
            raise ValueError("Could not verify that this version is available.")
        for other in bots:
            if other["game_id"] == info["game_id"] and other["bot_id"] != args.bot_id:
                if public_bot(other["bot_id"])["ranked"]:
                    raise ValueError("You already have another Bot on this game's ladder. "
                                     "Verify the target and obtain permission before leaving.")
    fields = ("bot_id", "game_id", "game", "name", "version_id", "version", "ranked", "ranked_version_id",
              "simple_io", "persistent", "open_source")
    plan = dict(action=args.action, account_id=args.author_id, **{k: info[k] for k in fields})
    return plan, dict(plan, rank=info["rank"], score=info["score"], latest_on_ladder=info["latest_on_ladder"])


def confirm(listing, args, plan, pending):
    if plan.get("conflict"):
        raise Uncertain("The ladder receipt conflicts with the target. Verify manually. Do not resubmit.",
                        error_code="TARGET_CONFLICT", status="conflict")
    current, result = inspect(listing, args)
    fields = ("account_id", "bot_id", "game_id", "version_id", "version", "simple_io", "persistent", "open_source")
    if current["ranked"] != (args.action == "join") or any(current[k] != plan[k] for k in fields):
        raise Uncertain("Could not verify ladder status for the original version. The record was kept. "
                        "Do not toggle again.")
    pending.unlink()
    return dict(result, dry_run=False, changed=True, reconciled=args.reconcile)


def execute(args):
    if args.action == "history":
        return recent(Session(), args)
    if args.accept_score_reset and not args.apply:
        raise ValueError("Use --accept-score-reset only with --apply ACCOUNT_ID.")
    client = Session()
    with locked(client, args) as (account, listing, path, original, slot):
        args.author_id = account
        pending = path.parent / "switch.json"
        if args.reconcile:
            return confirm(listing, args, original, pending)
        plan, result = inspect(listing, args)
        desired = args.action == "join"
        change = plan["ranked"] != desired
        if args.apply and original != plan:
            raise ValueError("The target, version or status differs from the preview. Preview again.")
        if not args.apply:
            slot.save(plan, compatible=compatible)
        if not args.apply or not change:
            return dict(result, dry_run=not args.apply, change_required=change, changed=False, score_reset_risk=change)
        if not args.accept_score_reset:
            raise ValueError("This may reset your score. Obtain explicit approval. "
                             "Preview again before applying with --accept-score-reset.")
        # Botzone offers only a toggle. Never retry an unresolved submission.
        if inspect(client.require(account), args)[0] != plan:
            raise ValueError("Ladder status or target changed before submission. Check again.")
        previews.invalidate(path)
        save_pending(pending, plan)
        phase = "submit"
        try:
            reply = post(client, "/mybots/rankbot", {"botid": args.bot_id})
            if receipt(reply, plan).get("receipt_conflict"):
                save_pending(pending, dict(plan, conflict=True))
                raise Uncertain("The receipt does not match the target.", status="conflict", error_code="TARGET_CONFLICT")
            if reply["bot"]["ranked"] is not desired:
                raise ValueError
            phase = "verify"
            return dict(confirm(client.require(account), args, plan, pending), previous_score=result["score"])
        except Rejected:
            pending.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
            status = "conflict" if error_info(exc)["error_code"] == "TARGET_CONFLICT" else "pending"
            raise Uncertain(f"Ladder status is unconfirmed. Run ladder.py {args.action} {args.bot_id} --reconcile. "
                            "Do not resubmit.",
                            **error_info(exc), action=args.action, phase=phase, status=status,
                            account_id=account, bot_id=args.bot_id,
                            next_command=["ladder.py", args.action, args.bot_id, "--reconcile"]) from None
