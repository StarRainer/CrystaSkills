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
        "challenge", allow_abbrev=False, help="按指定对手或策略挑战一局，默认预览",
        usage="%(prog)s BOT_ID TARGET [--apply ACCOUNT_ID] [--wait SECONDS]\n"
              "       %(prog)s BOT_ID --reconcile [--wait SECONDS]",
        description="预览和提交必须指定 TARGET，没有默认策略。交互时未指定且未授权代选就先询问。定时执行按任务选人，缺失则停止并报告。"
                    "按策略执行会从最新名单重选，只同意某人请用对手 Bot ID 重新预览和执行。")
    cmd.add_argument("bot_id", type=object_id, metavar="BOT_ID", help="本人 Bot ID")
    # Only recovery can omit the target. It must not select a new opponent.
    target = cmd.add_mutually_exclusive_group(required=True)
    manual.add_choice(target)
    write_options(cmd, allow_dry_run=True, reconcile_group=target)
    cmd.add_argument("--wait", type=positive, action=Once, metavar="SECONDS", help="执行或回查时等待秒数，默认 60，最多 300")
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
                **{k: me[k] for k in ("simple_io", "persistent", "open_source") if k in me})


def verify(client, args, record):
    """Require the receipt ID, both versioned players, a finished replay and ranked evidence."""
    mid, me, opponent = record["match_id"], record["bot"], record["opponent"]
    found = [row for row in ladder_control.history_rows(client, args) if row["match_id"] == mid]
    ranked = bool(found)
    if len(found) > 1:
        raise ValueError("回执对应多行天梯记录。")
    if ranked:
        # The authenticated table omits game and uses the replay link as the status cell.
        row = found[0]
        if row["status"] != "回放":
            return None
        if row.get("game_id", me["game_id"]) != me["game_id"]:
            raise ValueError("天梯对局与挑战游戏不符")
        row.update(game=me["game"], status="finished", selfplay=False)
    else:
        row = next((r for r in for_version(me, 1)["matches"] if r["match_id"] == mid), None)
        if row is None or match_status(row["status"]) != "finished":
            return None
    players = row["players"]
    if len(players) != 2 or {p["bot_id"] for p in players} != {me["bot_id"], opponent["bot_id"]}:
        raise ValueError("回执与双方 Bot 不符。")
    expected = {p["bot_id"]: p["author_id"] for p in (me, opponent)}
    if any("author_id" in p and p["author_id"] != expected[p["bot_id"]] for p in players):
        raise ValueError("对局作者与挑战记录不符")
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
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return dict(record, event="uncertain", submitted=None, phase="verify", **error_info(exc),
                        warning="回执和天梯记录均无法确认，稍后用 --reconcile 核对，勿重发。")
        return dict(record, event="uncertain", submitted=None,
                    unconfirmed_ids=[mid for mid in ids if mid not in record["before"]],
                    warning="没有可核实的回执，停止开局，请核对天梯记录。")
    deadline = time.monotonic() + args.wait
    result = record
    while True:
        try:
            confirmed = verify(client, args, record)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            return dict(result, phase="verify", **error_info(exc), warning="回执已保存，核验失败或受限，稍后用 --reconcile 复核，勿重发。")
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


def submit(client, args, path, original, listing):
    folder = path.parent
    if original["choice"] != args.choice:
        raise ValueError("选人方式与预览不符，请重新预览")
    journal = records(folder)
    if original["request_id"] in journal:
        raise Uncertain("本次挑战已有记录，勿重发。")
    before = ladder_control.recent(client, args)["match_ids"]
    # Check both sides on each read. A strategy can select a different eligible Bot.
    versions = {original["opponent_id"]: original["opponent_version_id"]}
    for attempt in range(2):
        result = select(client, args, listing if attempt == 0 else client.require(args.author_id))
        if any(original[k] != v for k, v in binding(args, result).items()):
            raise ValueError("账号、游戏、Bot 或版本与预览不符，请重新预览")
        opponent = result["selected"]
        if not opponent:
            return dict(result, dry_run=False, ready=False, submitted=False, event="not_submitted")
        if versions.setdefault(opponent["bot_id"], opponent["version_id"]) != opponent["version_id"]:
            raise ValueError("对手版本已变化，请重新预览")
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
        raise Uncertain("请暂停请求，恢复后用 --reconcile 核对，勿重发。", **error_info(exc),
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
    if args.reconcile and (args.choice or args.apply or args.dry_run):
        raise ValueError("--reconcile 只回查原操作，不可指定目标、预览或提交。")
    if not args.reconcile and not args.choice:
        raise ValueError("请指定对手 Bot ID 或策略。")
    if args.wait and (args.wait > 300 or not (args.apply or args.reconcile)):
        raise ValueError("--wait 仅在执行或回查时使用，最多 300 秒。")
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
            raise Uncertain("挑战结果待确认，稍后仅用 --reconcile 核验，勿重发。", **result)
        if result.get("event") == "rejected":
            raise Problem("平台明确拒绝了本次挑战。", status="rejected", error_code="REJECTED", phase="submit", **result)
        return result
