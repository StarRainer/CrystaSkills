"""Operate the site's toggle as an explicit, version-bound ladder change."""

import json
import re
from html.parser import HTMLParser

from history import inventory
from . import ID, SITE, object_id, timestamp
from .forms import mode, post
from .leaderboard import status
from .session import Session, Uncertain
from .versions import public_bot


def arguments(commands):
    for action, help_text in (("join", "参加天梯"), ("leave", "退出天梯"),
                              ("verify", "核实在榜版本"), ("history", "本人 Bot 最近天梯对局")):
        cmd = commands.add_parser(action, help=help_text)
        cmd.add_argument("bot_id", type=object_id)
        if action != "verify":
            cmd.add_argument("--author-id", type=object_id, required=True)
        if action != "history":
            cmd.add_argument("--version-id", type=object_id, required=True, help="目标版本的复制 ID")
        if action in ("join", "leave"):
            mode(cmd)
            cmd.add_argument("--accept-score-reset", action="store_true", help="确认接受积分可能被清零")


class Matches(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.current = set()
        if tag == "a" and self.current is not None:
            link = re.fullmatch(rf"/match/({ID})", dict(attrs).get("href") or "")
            if link:
                self.current.add(link[1])

    def handle_endtag(self, tag):
        if tag == "tr" and self.current is not None:
            if len(self.current) != 1:
                raise ValueError("无法核实天梯对局链接")
            self.rows.append(self.current.pop())
            self.current = None


def owned(client, args):
    bots = inventory(client.require(args.author_id))
    if sum(b["bot_id"] == args.bot_id for b in bots) != 1:
        raise ValueError("无法在本人列表中确认目标 Bot")
    return bots


def history_table(client, args):
    owned(client, args)
    path = "/mybots/detail/" + args.bot_id
    data = json.loads(client.fetch(path)[0])
    bot = data.get("bot") or {}
    if (data.get("success") is not True or bot.get("_id") != args.bot_id
            or (bot.get("user") or {}).get("_id") != args.author_id or not isinstance(data.get("table"), str)):
        raise ValueError("无法取得本人天梯对局表，请核实登录状态")
    return data["table"]


def recent(client, args):
    table = history_table(client, args)
    parser = Matches()
    parser.feed(table)
    parser.close()
    if (table.strip() and not parser.rows) or parser.current is not None:
        raise ValueError("天梯对局表结构异常")
    return dict(bot_id=args.bot_id, source=SITE + "/mybots/detail/" + args.bot_id, fetched_at=timestamp(), scope="recent",
                match_ids=list(dict.fromkeys(parser.rows)))


def snapshot(info, version_id):
    return dict(bot_id=info["bot_id"], version_id=info["version_id"], ranked=info["ranked"],
                ranked_version_id=info["ranked_version_id"], rank=info["rank"], score=info["score"],
                requested_version_id=version_id, on_ladder=info["ranked"] and info["ranked_version_id"] == version_id)


def inspect(client, args):
    bots = owned(client, args)
    info = status(args.bot_id)
    if info["author_id"] != args.author_id or info["version_id"] != args.version_id:
        raise ValueError("作者或最新版本已变化，停止切换")
    if info["ranked"] and info["ranked_version_id"] != args.version_id:
        raise ValueError("在榜版本与请求版本不同，停止切换")
    if args.action == "join" and not info["ranked"]:
        if info["disabled"] is not False:
            raise ValueError("无法确认版本可用")
        for other in bots:
            if other["game_id"] == info["game_id"] and other["bot_id"] != args.bot_id:
                if public_bot(other["bot_id"])["ranked"]:
                    raise ValueError("同游戏已有本人其他 Bot 在榜，请先核实目标与退榜授权")
    return snapshot(info, args.version_id)


def execute(args):
    if args.action == "verify":
        return snapshot(status(args.bot_id), args.version_id)
    client = Session()
    if args.action == "history":
        return recent(client, args)
    desired = args.action == "join"
    before = inspect(client, args)
    change = before["ranked"] != desired
    if not args.apply or not change:
        return dict(before, dry_run=not args.apply, change_required=change, changed=False, score_reset_risk=change)
    if not args.accept_score_reset:
        raise ValueError("切换可能清零积分，需明确授权并指定 --accept-score-reset")
    # The server only offers a toggle, with no compare-and-set or idempotency key.
    if inspect(client, args)["ranked"] != before["ranked"]:
        raise ValueError("上榜状态已变化，停止切换，请重新核对")
    try:
        reply = post(client, "/mybots/rankbot", {"botid": args.bot_id})
        if reply["bot"]["ranked"] is not desired or reply["bot"].get("_id", args.bot_id) != args.bot_id:
            raise ValueError
        after = inspect(client, args)
        if after["ranked"] != desired:
            raise ValueError
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        raise Uncertain("切换结果待核实，用 verify 检查，勿重复切换。") from None
    return dict(after, dry_run=False, changed=True, previous_score=before["score"])
