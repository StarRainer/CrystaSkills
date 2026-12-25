"""Only the authenticated manual form can establish challenge eligibility."""

import os

from history import inventory
from . import SITE, object_id, timestamp
from .catalog import select_game
from .ladder import require_active
from .leaderboard import status
from .rankmatch import RankMatch
from .versions import public_bot

STRATEGIES = ("highest", "lowest", "above", "below")


def temporary_profile():
    return os.name == "nt" and "#!sandbox." in os.environ.get("LOCALAPPDATA", "").lower()


def arguments(cmd, *, challenge=False):
    if challenge:
        cmd.add_argument("bot_id", type=object_id)
    else:
        who = cmd.add_mutually_exclusive_group()
        who.add_argument("bot_id", type=object_id, nargs="?")
        who.add_argument("--game", help="仅限本人该游戏只有一个 Bot")
    cmd.add_argument("--author-id", type=object_id, required=challenge)
    cmd.add_argument("--version-id", type=object_id, required=challenge, help="锁定本人在榜版本的复制 ID")
    selection = cmd.add_mutually_exclusive_group()
    selection.add_argument("--strategy", choices=STRATEGIES, help="在本次可挑战名单内选人")
    selection.add_argument("--opponent", type=object_id, help="指定可挑战 Bot ID，不替换")


def target(client, args, listing=None):
    if listing is None:
        listing = client.html("/mybots")
    account = client.identity(listing)["account_id"]
    if args.author_id and account != args.author_id:
        raise ValueError("登录账号与目标不符。")
    bots = inventory(listing)
    if args.bot_id:
        found = [b for b in bots if b["bot_id"] == args.bot_id]
    elif args.game:
        game = select_game(args.game)
        found = [b for b in bots if b["game_id"] == game["game_id"]]
    else:
        found = bots
    if len(found) != 1:
        raise ValueError("无法唯一确定本人 Bot，请用 history.py list --mine 核对后指定 Bot ID。")
    bot = found[0]
    me = public_bot(bot["bot_id"])
    if (me["author_id"] != account or me["game_id"] != bot["game_id"]
            or me["disabled"] is not False or me["ranked"] is not True
            or args.version_id and me["version_id"] != args.version_id):
        raise ValueError("本人 Bot 的账号、游戏、参赛状态或版本不符。")
    return {k: me[k] for k in ("author_id", "bot_id", "game_id", "game", "version_id",
                               "name", "author", "version", "score")}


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
    if (info["game_id"] != game_id or any(info[k] != row[k] for k in ("author_id", "version", "name", "author"))
            or abs(info["score"] - row["score"]) > 0.00501):
        raise ValueError("候选与排名信息已变化，无法核实当前名次，请刷新候选。")
    return dict(row, rank=info["rank"], version_id=info["version_id"], score=info["score"])


def choose(result, strategy, opponent):
    """Resolve ties against the public ranking without ever adding rows to the form."""
    me = result["bot"]
    rows = result["candidates"]
    if not rows:
        return None
    if opponent:
        item = next((r for r in rows if r["bot_id"] == opponent), None)
        return ranked(item, me["game_id"]) if item else None
    adjacent = strategy in ("above", "below")
    if adjacent and "rank" not in me:
        me.update(ranked(me, me["game_id"]))
    # Only scores tied at the selection boundary require a rank lookup.
    for score in sorted({r["score"] for r in rows}, reverse=strategy in ("highest", "below")):
        if ((strategy == "above" and score < me["score"])
                or (strategy == "below" and score > me["score"])):
            continue
        group = [ranked(r, me["game_id"]) for r in rows if r["score"] == score]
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
