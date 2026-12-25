"""Parse public Botzone replays without executing scripts."""

import json
import re
from collections import Counter
from statistics import median

from . import ID, SITE, timestamp


def json_field(html, field):
    found = re.search(rf"(?m)^[ \t]*(?:var\s+)?{field}\s*=\s*", html)
    if not found:
        raise ValueError(f"回放缺少 {field}，请检查是否公开或页面是否改变")
    return json.JSONDecoder().raw_decode(html, found.end())[0]


def analyze(html, mid, include_turns=False, debug=False):
    players = json_field(html, "playerNames")
    log = json_field(html, "_rawLogJSON")
    if isinstance(log, str):
        log = json.loads(log)
    if not isinstance(log, list) or not log or not isinstance(players, list) or not players:
        raise ValueError("无法读取回放")
    last = log[-1].get("output", {})
    if last.get("command") != "finish":
        raise ValueError("回放尚未结束或裁判未正常结束")
    scores = last.get("content", {})
    turns = []
    for i, event in enumerate(log):
        for slot, action in event.items():
            if not slot.isdigit() or not isinstance(action, dict):
                continue
            if int(slot) >= len(players):
                raise ValueError("回放玩家序号越界")
            turn = {"log_index": i, "seat": int(slot), "time_ms": action.get("time"),
                    "verdict": action.get("verdict"), "response": action.get("response")}
            if debug:
                turn["debug"] = action.get("debug")
            turns.append(turn)
    if not turns:
        raise ValueError("回放没有可识别的选手行动")
    summary = []
    for i, person in enumerate(players):
        moves = [m for m in turns if m["seat"] == i]
        times = [m["time_ms"] for m in moves if isinstance(m["time_ms"], (float, int))]
        avatar = re.fullmatch(rf"/avatar/({ID})\.png", person.get("imgid") or "")
        identity = person.get("id")
        summary.append({"seat": i, "name": person["name"], "actions": len(moves),
                        "account_id": avatar[1] if avatar else None,
                        "player_id": identity if isinstance(identity, str) and re.fullmatch(ID, identity) else None,
                        "score": scores.get(str(i)) if isinstance(scores, dict) else None,
                        "verdicts": dict(Counter(str(m["verdict"]) for m in moves)),
                        "timed_actions": len(times), "median_ms": median(times) if times else None,
                        "max_ms": max(times) if times else None})
    result = {"source": SITE + "/match/" + mid, "match_id": mid, "fetched_at": timestamp(),
              "players": summary, "actions": len(turns)}
    if include_turns or debug:
        result["turns"] = turns
    return result
