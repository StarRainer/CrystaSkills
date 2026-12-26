"""Only the authenticated manual form can establish challenge eligibility."""

import argparse
import math
import os

from .bots import check_listing, inventory
from . import SITE, object_id, timestamp
from .catalog import select_game
from .leaderboard import status
from .rankmatch import RankMatch
from .writes import Once

STRATEGIES = ("highest", "lowest", "above", "below")


def temporary_profile():
    return os.name == "nt" and "#!sandbox." in os.environ.get("LOCALAPPDATA", "").lower()


def add_choice(group):
    group.add_argument("choice", nargs="?", metavar="TARGET",
                       help="Opponent Bot ID or one of " + ", ".join(STRATEGIES))


def arguments(cmd):
    cmd.add_argument("bot_id", type=object_id, nargs="?", metavar="BOT_ID",
                     help="Omit only if your Bot can be identified uniquely")
    cmd.add_argument("--game", action=Once, help="Use only if you have one Bot for this game")
    add_choice(cmd)


def parse_choice(parser, args):
    choice = args.choice
    args.strategy = choice if choice in STRATEGIES else None
    args.opponent = None
    if choice and not args.strategy:
        try:
            args.opponent = object_id(choice)
        except argparse.ArgumentTypeError:
            parser.error("Specify an opponent Bot ID or highest, lowest, above or below.")
    if choice == "" or (args.opponent and args.opponent == args.bot_id):
        parser.error("Choose another valid Bot or strategy.")


def require_active(info, version_id):
    if (info["ranked"] is not True or info["disabled"] is not False or info["ranked_version"] != info["version"]
            or type(info["rank"]) is not int or info["rank"] <= 0
            or type(info["score"]) not in (int, float) or not math.isfinite(info["score"])
            or info["ranked_version_id"] != info["version_id"] or (version_id and version_id != info["version_id"])):
        raise ValueError("The Bot is unranked, disabled or ranked with a different version.")


def target(client, args, listing=None, account=None):
    if listing is None:
        listing = client.html("/mybots")
    if account is None:
        account = client.identity(listing)["account_id"]
    bots = inventory(listing)
    if args.bot_id:
        found = [b for b in bots if b["bot_id"] == args.bot_id]
    elif args.game is not None:
        game = select_game(args.game)
        found = [b for b in bots if b["game_id"] == game["game_id"]]
    else:
        found = bots
    if not found:
        raise ValueError("No matching Bot in your account. Check bot.py list.")
    if len({b["bot_id"] for b in found}) != len(found):
        raise ValueError("Duplicate Bot ID in your account. Stopped.")
    if len(found) > 1:
        options = ", ".join(f"{b['name']!r} ({b['bot_id']})" for b in found[:10])
        raise ValueError("Specify your Bot ID. Up to 10 matches follow. " + options)
    bot = found[0]
    me = status(bot["bot_id"])
    if me["author_id"] != account or me["game_id"] != bot["game_id"] or me["bot_id"] != bot["bot_id"]:
        raise ValueError("The Bot does not match your account or game.")
    check_listing(bots, me)
    require_active(me, None)
    return {k: me[k] for k in ("author_id", "bot_id", "game_id", "game", "version_id", "name", "author",
                               "version", "score", "rank", "simple_io", "persistent", "open_source")}


def form_path(me):
    return "/game/ranklist/match/" + me["bot_id"]


def roster(client, me):
    path = form_path(me)
    form = RankMatch(me).parse(client.html(path))
    return dict(kind="manual_opponents", bot=me, scope="current_form", source=SITE + path,
                fetched_at=timestamp(), **form)


def ranked(row, game_id):
    info = status(row["bot_id"])
    require_active(info, row.get("version_id"))
    if (info["game_id"] != game_id or any(info[k] != row[k] for k in ("bot_id", "author_id", "version", "name", "author"))
            or abs(info["score"] - row["score"]) > 0.00501):
        raise ValueError("The roster or ranks have changed. Refresh the opponents list to verify your rank.")
    return dict(row, rank=info["rank"], version_id=info["version_id"], score=info["score"])


def choose(result, strategy, opponent):
    """Resolve ties against the public ranking without ever adding rows to the form."""
    me = result["bot"]
    rows = result["candidates"]
    if not rows:
        return None
    seen = {me["rank"]}

    def candidate(row):
        item = ranked(row, me["game_id"])
        if item["rank"] in seen:
            raise ValueError("Conflicting opponent ranks. Query again.")
        seen.add(item["rank"])
        return item

    if opponent:
        item = next((r for r in rows if r["bot_id"] == opponent), None)
        return candidate(item) if item else None
    adjacent = strategy in ("above", "below")
    # Only scores tied at the selection boundary require a rank lookup.
    for score in sorted({r["score"] for r in rows}, reverse=strategy in ("highest", "below")):
        # The form rounds to two decimals, so resolve the boundary by rank.
        if ((strategy == "above" and score < me["score"] - 0.00501)
                or (strategy == "below" and score > me["score"] + 0.00501)):
            continue
        group = [candidate(r) for r in rows if r["score"] == score]
        if adjacent:
            if strategy == "above":
                group = [r for r in group if r["rank"] < me["rank"]]
            else:
                group = [r for r in group if r["rank"] > me["rank"]]
        if group:
            best = min if strategy in ("highest", "below") else max
            return best(group, key=lambda r: r["rank"])
    return None


def select(result, args):
    if args.strategy or args.opponent:
        result["selected"] = choose(result, args.strategy, args.opponent)
        if not result["selected"] and not result["reason"]:
            result["reason"] = "opponent_unavailable" if args.opponent else "no_matching_rank"
    return result
