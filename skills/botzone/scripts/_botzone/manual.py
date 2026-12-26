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
                       help="对手 Bot ID，或 " + "、".join(STRATEGIES))


def arguments(cmd):
    cmd.add_argument("bot_id", type=object_id, nargs="?", metavar="BOT_ID", help="省略时需能唯一确定本人 Bot")
    cmd.add_argument("--game", action=Once, help="仅限本人该游戏只有一个 Bot")
    add_choice(cmd)


def parse_choice(parser, args):
    choice = args.choice
    args.strategy = choice if choice in STRATEGIES else None
    args.opponent = None
    if choice and not args.strategy:
        try:
            args.opponent = object_id(choice)
        except argparse.ArgumentTypeError:
            parser.error("请提供对手 Bot ID 或 highest、lowest、above、below")
    if choice == "" or (args.opponent and args.opponent == args.bot_id):
        parser.error("请指定有效的其他 Bot 或策略")


def require_active(info, version_id):
    if (info["ranked"] is not True or info["disabled"] is not False or info["ranked_version"] != info["version"]
            or type(info["rank"]) is not int or info["rank"] <= 0
            or type(info["score"]) not in (int, float) or not math.isfinite(info["score"])
            or info["ranked_version_id"] != info["version_id"] or (version_id and version_id != info["version_id"])):
        raise ValueError("未上榜、版本禁用或天梯与指定版本不符，已停止")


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
        raise ValueError("没有匹配的本人 Bot，请用 bot.py list 核对。")
    if len({b["bot_id"] for b in found}) != len(found):
        raise ValueError("本人列表出现重复 Bot ID，已停止")
    if len(found) > 1:
        options = "、".join(f"{b['name']!r} ({b['bot_id']})" for b in found[:10])
        raise ValueError("请指定本人 Bot ID，匹配项（最多十个）：" + options)
    bot = found[0]
    me = status(bot["bot_id"])
    if me["author_id"] != account or me["game_id"] != bot["game_id"] or me["bot_id"] != bot["bot_id"]:
        raise ValueError("本人 Bot 的账号或游戏不符。")
    check_listing(bots, me)
    require_active(me, None)
    return {k: me[k] for k in ("author_id", "bot_id", "game_id", "game", "version_id", "name", "author",
                               "version", "score", "rank", "simple_io", "persistent", "open_source") if k in me}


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
        raise ValueError("候选与排名信息已变化，无法核实当前名次，请刷新候选。")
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
            raise ValueError("候选名次冲突，请重新查询")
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
