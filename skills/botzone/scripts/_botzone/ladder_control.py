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
from .writes import save_state, write_options


def arguments(commands):
    for action, label in (("join", "参加天梯"), ("leave", "退出天梯"), ("history", "本人 Bot 最近天梯对局")):
        cmd = commands.add_parser(action, allow_abbrev=False, help=label,
                                  description=label + ("，仅限当前账号" if action == "history" else "，默认预览，切换可能清零积分"))
        cmd.add_argument("bot_id", type=object_id, metavar="BOT_ID")
        if action != "history":
            write_options(cmd, allow_dry_run=True)
            cmd.add_argument("--accept-score-reset", action="store_true", help="执行切换时确认接受积分可能被清零")


def owned(listing, bot_id):
    bots = inventory(listing)
    if sum(b["bot_id"] == bot_id for b in bots) != 1:
        raise ValueError("无法在本人列表中确认目标 Bot")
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
        raise ValueError("无法取得本人天梯对局表，请核实登录状态")
    if (bot.get("game") or {}).get("_id", game) != game:
        raise ValueError("本人列表与对局表的游戏不符")
    return data["table"], game, account


def history_rows(client, args):
    table, game, account = history_table(client, args)
    parser = MatchTable(ladder=True)
    parser.feed(table)
    parser.close()
    if (table.strip() and not parser.rows) or parser.row is not None:
        raise ValueError("天梯对局表结构异常")
    for row in parser.rows:
        if row.get("game_id", game) != game:
            raise ValueError("天梯对局所属游戏不符")
        for player in row["players"]:
            if player["bot_id"] == args.bot_id and player.get("author_id", account) != account:
                raise ValueError("天梯对局中的本人账号不符")
    return parser.rows


def recent(client, args):
    matches = {}
    for row in history_rows(client, args):
        players = row["players"]
        seats = [p["seat"] for p in players if p["bot_id"] == args.bot_id]
        if players and len(seats) != 1:
            raise ValueError("天梯对局中的本人 Bot 身份不明确")
        seat = seats[0] if seats else None
        finished = row["status"] == "回放"
        row.update(seat=seat, result=result_for(players, seat) if finished and seats else None)
        mid = row["match_id"]
        if mid in matches and matches[mid] != row:
            raise ValueError("同一对局的天梯记录不一致")
        matches[mid] = row
    return dict(bot_id=args.bot_id, source=SITE + "/mybots/detail/" + args.bot_id, fetched_at=timestamp(),
                scope="recent", match_ids=list(matches), matches=list(matches.values()))


def inspect(listing, args):
    bots = owned(listing, args.bot_id)
    info = status(args.bot_id)
    if info["author_id"] != args.author_id or info["bot_id"] != args.bot_id:
        raise ValueError("作者或 Bot 不符，停止切换")
    check_listing(bots, info)
    if info["ranked"] and not info["latest_on_ladder"]:
        raise ValueError("在榜版本与最新版不同，请先用 status 核实")
    if args.action == "join" and not info["ranked"]:
        if info["disabled"] is not False:
            raise ValueError("无法确认版本可用")
        for other in bots:
            if other["game_id"] == info["game_id"] and other["bot_id"] != args.bot_id:
                if public_bot(other["bot_id"])["ranked"]:
                    raise ValueError("同游戏已有本人其他 Bot 在榜，请先核实目标与退榜授权")
    fields = ("bot_id", "game_id", "game", "name", "version_id", "version", "ranked", "ranked_version_id")
    plan = dict(action=args.action, account_id=args.author_id, **{k: info[k] for k in fields})
    plan.update({k: info[k] for k in ("simple_io", "persistent", "open_source") if k in info})
    return plan, dict(plan, rank=info["rank"], score=info["score"], latest_on_ladder=info["latest_on_ladder"])


def confirm(listing, args, plan, pending):
    if plan.get("conflict"):
        raise Uncertain("切换回执与目标冲突，请人工核对，勿重发", error_code="TARGET_CONFLICT", status="conflict")
    current, result = inspect(listing, args)
    if (current["ranked"] != (args.action == "join") or
            any(current[k] != plan[k] for k in ("account_id", "bot_id", "game_id", "version_id", "version")) or
            any(k in plan and current.get(k) != plan[k] for k in ("simple_io", "persistent", "open_source"))):
        raise Uncertain("无法确认原版本的天梯状态，保留记录，勿重复切换。")
    pending.unlink()
    return dict(result, dry_run=False, changed=True, reconciled=args.reconcile)


def execute(args):
    if args.action == "history":
        return recent(Session(), args)
    if args.accept_score_reset and not args.apply:
        raise ValueError("积分风险确认只能与 --apply 账号ID 同时使用")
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
            raise ValueError("预览的目标、版本或状态已变化，停止切换，请重新预览")
        if not args.apply:
            slot.save(plan, compatible=compatible)
        if not args.apply or not change:
            return dict(result, dry_run=not args.apply, change_required=change, changed=False, score_reset_risk=change)
        if not args.accept_score_reset:
            raise ValueError("切换可能清零积分，需明确授权并指定 --accept-score-reset")
        # Botzone offers only a toggle. Never retry an unresolved submission.
        if inspect(client.require(account), args)[0] != plan:
            raise ValueError("上榜状态或目标已变化，停止切换，请重新核对")
        previews.invalidate(path)
        save_state(pending, plan, True)
        phase = "submit"
        try:
            reply = post(client, "/mybots/rankbot", {"botid": args.bot_id})
            if receipt(reply, plan).get("receipt_conflict"):
                save_state(pending, dict(plan, conflict=True), True)
                raise Uncertain("回执与目标不符", status="conflict", error_code="TARGET_CONFLICT")
            if reply["bot"]["ranked"] is not desired:
                raise ValueError
            phase = "verify"
            return dict(confirm(client.require(account), args, plan, pending), previous_score=result["score"])
        except Rejected:
            pending.unlink()
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
            status = "conflict" if error_info(exc)["error_code"] == "TARGET_CONFLICT" else "pending"
            raise Uncertain(f"切换结果待核实，用 {args.action} {args.bot_id} --reconcile 回查，勿重发。",
                            **error_info(exc), action=args.action, phase=phase, status=status,
                            account_id=account, bot_id=args.bot_id,
                            next_command=["ladder.py", args.action, args.bot_id, "--reconcile"]) from None
