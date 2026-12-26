"""Validate active versions and summarize previously recorded ladder samples offline."""

import json
import math
import re
from collections import Counter

from . import ID
from .report import split


def require_active(info, version_id):
    if (info["ranked"] is not True or info["disabled"] is not False or info["ranked_version"] != info["version"]
            or type(info["rank"]) is not int or info["rank"] <= 0
            or type(info["score"]) not in (int, float) or not math.isfinite(info["score"])
            or info["ranked_version_id"] != info["version_id"] or (version_id and version_id != info["version_id"])):
        raise ValueError("未上榜、版本禁用或天梯与指定版本不符，已停止")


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
