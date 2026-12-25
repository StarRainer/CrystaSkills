"""A single manual ladder request, with a durable pre-send record and read-only recovery."""

import json
import re
import time

from . import ID, RateLimited, SITE, positive
from . import ladder_control, manual
from .forms import Rejected, post
from .matchlist import MatchTable, for_version, result_for, verify_replay
from .series import append, exclusive
from .session import Session, Uncertain, location


def arguments(commands):
    cmd = commands.add_parser("challenge", allow_abbrev=False, help="预览、发起一次或核验一次手动天梯挑战")
    manual.arguments(cmd, challenge=True)
    mode = cmd.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只预览（默认）")
    mode.add_argument("--apply", action="store_true", help="按授权提交一次，同一请求编号不会重发")
    mode.add_argument("--check", action="store_true", help="按请求编号只读回查，不开局")
    cmd.add_argument("--request-id", help="为同一次授权保留的唯一编号，提交和回查必填")
    cmd.add_argument("--wait", type=positive, default=60, help="回查等待秒数，默认 60，最多 300")


def directory(author_id):
    if manual.temporary_profile():
        raise ValueError("Windows 应用目录已重定向，无法保证挑战记录持久化。请用固定用户环境预检。")
    return location().parent / "ladder" / author_id


def preview(client, args):
    me = manual.target(client, args)
    me.update(manual.ranked(me, me["game_id"]))
    result = manual.select(manual.roster(client, me), args)
    result.pop("candidates")
    return dict(result, kind="manual_challenge", dry_run=True, request_id=args.request_id,
                submitted=False, ready=result["selected"] is not None)


def records(folder):
    """Keep the last durable event per request, failing closed on a torn journal."""
    path = folder / "events.jsonl"
    latest = {}
    if path.exists():
        with path.open(encoding="utf8") as log:
            for line in log:
                entry = json.loads(line)
                if not line.endswith("\n") or entry["event"] not in (
                        "sending", "submitted", "verified", "rejected"):
                    raise ValueError("挑战记录异常，请手动核对，勿重复开局。")
                latest[entry["request_id"]] = entry
    return latest


def verify(client, args, record):
    """Require the receipt ID, both versioned players, a finished replay and ranked evidence."""
    mid, me, opponent = record["match_id"], record["bot"], record["opponent"]
    table = MatchTable()
    table.feed(ladder_control.history_table(client, args))
    table.close()
    found = [row for row in table.rows if row["match_id"] == mid]
    ranked = bool(found)
    if len(found) > 1:
        raise ValueError("回执对应多行天梯记录。")
    if ranked:
        # The authenticated table omits game and uses the replay link as the status cell.
        row = found[0]
        if row["status"] != "回放":
            return None
        row.update(game=me["game"], status="已完成", selfplay=False)
    else:
        row = next((r for r in for_version(me, 1)["matches"] if r["match_id"] == mid), None)
        if row is None or row["status"] not in ("已完成", "Finished", "Completed"):
            return None
    players = row["players"]
    if len(players) != 2 or {p["bot_id"] for p in players} != {me["bot_id"], opponent["bot_id"]}:
        raise ValueError("回执与双方 Bot 不符。")
    proof = verify_replay(row, me)
    seat, = proof["seats"]
    other = proof["players"][1 - seat]
    if (proof["judge_error"] or players[1 - seat]["version"] != opponent["version"]
            or players[1 - seat]["name"] != opponent["name"] or players[1 - seat]["author"] != opponent["author"]
            or other["player_id"] not in (None, opponent["version_id"])
            or other["account_id"] not in (None, opponent["author_id"])):
        raise ValueError("对手版本、账号或终局不符。")
    return dict(finished=True, ranked_confirmed=ranked, seat=seat, result=result_for(players, seat),
                scores=[p["score"] for p in players])


def follow(client, args, folder, record):
    if record["event"] in ("verified", "rejected"):
        return record
    if record["event"] == "sending":
        # No receipt. Even one new ranked game might be automatic.
        try:
            ids = ladder_control.recent(client, args)["match_ids"]
        except (OSError, ValueError, KeyError, TypeError):
            return dict(record, event="uncertain", submitted=None,
                        warning="回执和天梯记录均无法确认，稍后用 --check 核对，勿重发。")
        return dict(record, event="uncertain", submitted=None,
                    unconfirmed_ids=[mid for mid in ids if mid not in record["before"]],
                    warning="没有可核实的回执，停止开局，请核对天梯记录。")
    deadline = time.monotonic() + args.wait
    result = record
    while True:
        try:
            confirmed = verify(client, args, record)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            return dict(result, warning="回执已保存，核验失败或受限，稍后用 --check 复核，勿重发。")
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
        raise Uncertain("无法保存挑战进度，核对本地记录和线上状态，勿重发。") from None


def submit(client, args, folder):
    before = ladder_control.recent(client, args)["match_ids"]
    plan = preview(client, args)
    if not plan["ready"]:
        return dict(plan, dry_run=False, event="not_submitted")
    me, previous = plan["bot"], plan["selected"]
    # A strategy applies to the latest roster. A named target must never be substituted.
    fresh = manual.roster(client, me)
    opponent = manual.choose(fresh, args.strategy, args.opponent)
    if not opponent or (opponent["bot_id"] == previous["bot_id"]
                        and opponent["version_id"] != previous["version_id"]):
        raise ValueError("候选已变化，未提交，请重新预览。")
    request = dict(request_id=args.request_id, bot=me, opponent=opponent,
                   strategy=args.strategy, before=before)
    record = transition(folder, request, "sending")
    try:
        reply = post(client, manual.form_path(me), {me["bot_id"]: "true", opponent["bot_id"]: "true"})
    except Rejected:
        return transition(folder, record, "rejected", submitted=False)
    except RateLimited:
        raise Uncertain("平台限流，暂停请求，稍后用 --check 核对，勿重发。") from None
    except (OSError, ValueError, KeyError, TypeError):
        return follow(client, args, folder, record)
    mid = reply.get("matchid")
    if not isinstance(mid, str) or not re.fullmatch(ID, mid) or mid in before:
        return follow(client, args, folder, record)
    receipt = transition(folder, record, "submitted", submitted=True, match_id=mid,
                         source=SITE + "/match/" + mid, ranked_confirmed=False)
    return follow(client, args, folder, receipt)


def execute(args):
    if args.check and (args.opponent or args.strategy):
        raise ValueError("--check 只需原请求编号、本人 Bot 与版本，不重新选人。")
    if not args.check and not (args.opponent or args.strategy):
        raise ValueError("请提供 --strategy 或 --opponent。")
    if args.wait > 300:
        raise ValueError("--wait 最多 300 秒。")
    if not args.apply and not args.check:
        return preview(Session(), args)
    if args.request_id == "REQUEST_KEY" or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.request_id or ""):
        raise ValueError("提交和核验须提供 --request-id（1 至 64 个字母、数字、下划线或短横线）。")
    folder = directory(args.author_id)
    client = Session()
    folder.mkdir(parents=True, exist_ok=True)
    with exclusive(folder):
        journal = records(folder)
        prior = journal.get(args.request_id)
        if prior:
            me = prior["bot"]
            if (me["bot_id"] != args.bot_id or me["author_id"] != args.author_id
                    or me["version_id"] != args.version_id or (args.apply and (
                        args.strategy != prior["strategy"]
                        or args.opponent and args.opponent != prior["opponent"]["bot_id"]))):
                raise ValueError("原请求的目标、版本或策略不符，未提交。")
            client.require(args.author_id)
            return follow(client, args, folder, prior)
        if args.check:
            raise ValueError("未找到该请求的记录，未提交。")
        for op in journal.values():
            if op["event"] in ("sending", "submitted"):
                raise ValueError("有待核验的挑战，请先用 --check 回查 " + op["request_id"])
        return submit(client, args, folder)
