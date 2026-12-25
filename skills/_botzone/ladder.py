"""Read-only ladder observations and candidate selection. No game creation."""

import json
import math
import os
import re
import time
from collections import Counter

from . import ID, SITE, RateLimited, timestamp
from .catalog import fetch
from .leaderboard import PAGE_SIZE, leaders, status
from .matchlist import for_version, result_for, verify_replay
from .report import split
from .series import eligible, exclusive
from .versions import public_bot


def require_active(info, version_id):
    if (info["ranked"] is not True or info["disabled"] is not False or info["ranked_version"] != info["version"]
            or type(info["rank"]) is not int or info["rank"] <= 0
            or type(info["score"]) not in (int, float) or not math.isfinite(info["score"])
            or info["ranked_version_id"] != info["version_id"] or (version_id and version_id != info["version_id"])):
        raise ValueError("未上榜、版本禁用或天梯与指定版本不符，已停止")


def positions(me, window, strategy, pages):
    """Reuse the caller's rank page. Never substitute a different adjacent rank."""
    last = window["last"]
    if last is not None and last < window["index"]:
        raise ValueError("榜单分页发生变化，请重新查询")
    if strategy == "lowest" and last is None:
        raise ValueError("没有找到榜单末页，无法确定最低分")
    adjacent = strategy in ("above", "below")
    if adjacent:
        target = me["rank"] + (-1 if strategy == "above" else 1)
        if target < 1 or (last is not None and target > (last + 1) * PAGE_SIZE):
            return
        index = (target - 1) // PAGE_SIZE
    else:
        index = last if strategy == "lowest" else 0

    while index >= 0 and (last is None or index <= last):
        if index == window["index"]:
            rows = window["rows"]
        else:
            path = f"/game/ranklist/{me['game_id']}?page={index}"
            rows = leaders(fetch(path), 1 + index * PAGE_SIZE)
            pages.append(SITE + path)
        if adjacent:
            yield from (row for row in rows if row["rank"] == target)
            return
        if strategy == "lowest":
            if not rows:
                raise ValueError("榜单末页已变化，请重新查询")
            yield from reversed(rows)
            index -= 1
        else:
            yield from rows
            if len(rows) < PAGE_SIZE:
                return
            index += 1


def plan(args):
    window = {}
    me = status(args.bot_id, window=window)
    require_active(me, args.version_id)
    done = args.target is not None and me["score"] >= args.target
    bot = {key: me[key] for key in ("bot_id", "game_id", "game", "author_id", "name", "version",
                                    "version_id", "rank", "score")}
    result = dict(schema=1, kind="ladder_candidates", strategy=args.strategy, bot=bot, target=args.target,
                  target_reached=done, candidates=[], generated=timestamp(), created_games=0,
                  skipped=[], pages=[me["rank_source"]])
    if done:
        return result
    seen = set()
    for item in positions(me, window, args.strategy, result["pages"]):
        bid = item["bot_id"]
        if bid in seen or (bid == me["bot_id"] and item["rank"] != me["rank"]):
            raise ValueError("跨页排名发生变化，请重新查询")
        seen.add(bid)
        if (bid == me["bot_id"] or item["author_id"] == me["author_id"]
                or not re.fullmatch(ID, item["author_id"] or "") or not math.isfinite(item["score"])):
            result["skipped"].append(bid)
            continue
        if not eligible(public_bot(bid), item, me["game_id"], me["author_id"]):
            result["skipped"].append(bid)
            continue
        opponent = {k: item[k] for k in ("bot_id", "author_id", "author", "name", "copy_id",
                                        "version", "rank", "score")}
        result["candidates"].append(opponent)
        if len(result["candidates"]) == args.limit:
            break
    if not result["candidates"]:
        result["reason"] = ("目标不可选" if result["skipped"] else "没有对应名次")
    return result


def new_state():
    return dict(samples=[], games={}, unverified={})


def read_state(folder):
    path = folder / "ladder.jsonl"
    if path.is_symlink():
        raise ValueError("请使用原始监控文件")
    state = new_state()
    identity = ("game_id", "author_id", "bot_id", "version_id", "version")
    with path.open(encoding="utf8") as stream:
        for index, line in enumerate(stream, 1):
            if not line.endswith("\n"):
                raise ValueError("监控记录末行不完整，请核查后再恢复")
            record = json.loads(line)
            if record["schema"] != 1 or record["seq"] != index:
                raise ValueError("监控记录顺序异常")
            sample = record["sample"]
            first = state["samples"][0] if state["samples"] else sample
            require_active(sample, first["version_id"])
            if any(first[k] != sample[k] for k in identity):
                raise ValueError("监控目录混入其他 Bot 或版本")
            state["samples"].append(sample)
            for match in record["games"]:
                mid = match["match_id"]
                if (not re.fullmatch(ID, mid) or mid in state["games"]
                        or match["version_id"] != first["version_id"] or match["bot_id"] != first["bot_id"]):
                    raise ValueError("对局记录与监控版本不一致")
                if match["kind"] != "selfplay":
                    if (match["kind"] != "unknown" or type(match["seat"]) is not int or match["seat"] not in (0, 1)
                            or match["result"] not in ("win", "draw", "loss") or match["opponent"] == first["bot_id"]
                            or not re.fullmatch(ID, match["opponent"])):
                        raise ValueError("对局席位、对手或结果异常")
                state["games"][mid] = match
            state["unverified"] = record["unverified"]
            if set(state["unverified"]) & state["games"].keys():
                raise ValueError("已确认和未确认的对局 ID 冲突")
    if not state["samples"]:
        raise ValueError("天梯监控数据不完整")
    return state


def save_sample(folder, state, games):
    # Append one bounded delta per sample. Refuse truncated logs when resuming.
    path = folder / "ladder.jsonl"
    seq = len(state["samples"])
    item = dict(schema=1, seq=seq, sample=state["samples"][-1], games=games, unverified=state["unverified"])
    data = json.dumps(item, ensure_ascii=False, allow_nan=False)
    with path.open("x" if seq == 1 else "a", encoding="utf8") as stream:
        stream.write(data + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def game_summary(row, info):
    meta = dict(match_id=row["match_id"], bot_id=info["bot_id"], version_id=info["version_id"],
                date=row["date"], source=row["source"])
    if row["selfplay"]:
        return dict(meta, kind="selfplay")
    proof = verify_replay(row, info)
    seat, = proof["seats"]
    player = proof["players"][seat]
    other = row["players"][1 - seat]
    return dict(meta, kind="unknown", seat=seat, opponent=other["bot_id"], opponent_version=other["version"],
                result=result_for(row["players"], seat), version_source=proof["version_source"],
                actions=player["actions"], verdicts=player["verdicts"], max_ms=player["max_ms"],
                opponent_verdicts=proof["players"][1 - seat]["verdicts"])


def sample(state, args):
    info = status(args.bot_id)
    require_active(info, args.version_id)
    if state["samples"] and any(info[k] != state["samples"][0][k]
                                for k in ("game_id", "author_id", "bot_id", "version_id", "version")):
        raise ValueError("跨 Bot 或版本请新建监控目录")
    additions = []
    if args.pages:
        matches = for_version(info, args.pages, args.before)
        info.update(scanned=matches["scanned"], sources=matches["sources"], next_before=matches["next_before"])
        for row in matches["matches"]:
            mid = row["match_id"]
            if mid in state["games"]:
                continue
            try:
                state["games"][mid] = game_summary(row, info)
                additions.append(state["games"][mid])
            except RateLimited:
                raise
            except (ValueError, KeyError, TypeError, IndexError, OSError, AttributeError):
                state["unverified"][mid] = "无法核验双方身份、版本或终局"
                continue
            state["unverified"].pop(mid, None)
    state["samples"].append(info)
    return info, additions


def watch(args):
    folder = args.out
    if not args.resume:
        if folder.exists():
            raise ValueError("目录已存在，请使用 --resume 或选择新目录")
        state = new_state()
        latest, additions = sample(state, args)
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        (folder / ".gitignore").write_text("*\n", encoding="ascii")
    with exclusive(folder):
        if args.resume:
            state = read_state(folder)
        for index in range(args.samples):
            if index:
                time.sleep(args.interval)
            if args.resume or index:
                latest, additions = sample(state, args)
            save_sample(folder, state, additions)
            if args.target is not None and latest["score"] >= args.target:
                break
    return dict(latest=latest, samples=len(state["samples"]), games=len(state["games"]),
                unverified=list(state["unverified"]), path=str(folder / "ladder.jsonl"))


def report(folder, ranked=(), unranked=()):
    state = read_state(folder)
    first, latest = state["samples"][0], state["samples"][-1]
    yes, no = set(ranked), set(unranked)
    if yes & no or (yes | no) - state["games"].keys():
        raise ValueError("天梯标注冲突或该局未经回放核实")
    rows, counted = [], []
    for mid, item in state["games"].items():
        if item["kind"] == "selfplay":
            if mid in yes:
                raise ValueError("不能将自测计入天梯")
            rows.append(item)
            continue
        if item["kind"] != "unknown":
            raise ValueError("原始样本不应自行标注计分")
        if mid in yes:
            counted.append(item)
        kind = "ranked" if mid in yes else ("unranked" if mid in no else "unknown")
        rows.append(dict(item, kind=kind, classification_source="manual" if mid in (yes | no) else None))
    return dict(latest=latest, score_delta=round(latest["score"] - first["score"], 3),
                places_gained=first["rank"] - latest["rank"], samples=len(state["samples"]),
                by_kind=dict(Counter(row["kind"] for row in rows)), ranked=split(counted),
                anomalies=[row["match_id"] for row in counted if any(
                    set(row[k]) != {"OK"} for k in ("verdicts", "opponent_verdicts"))],
                matches=rows, unverified=state["unverified"])
