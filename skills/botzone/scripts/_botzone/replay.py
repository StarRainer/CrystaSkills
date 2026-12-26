"""Decode public replay data without evaluating page scripts or interpreting game rules."""

import json
import re

from . import ID, SITE


def json_field(html, field, *, optional=False):
    found = re.search(rf"(?m)^[ \t]*(?:(?:var|let|const)\s+)?{field}\s*=\s*", html)
    if not found:
        if optional:
            return None
        raise ValueError(f"回放缺少 {field}，请检查是否公开或页面是否改变")
    return json.JSONDecoder().raw_decode(html, found.end())[0]


def validate_log(log, players):
    if not isinstance(log, list) or not log or not isinstance(players, list) or not players:
        raise ValueError("无法读取回放")
    if not all(isinstance(event, dict) for event in log) or not all(isinstance(p, dict) for p in players):
        raise ValueError("回放行动或玩家格式错误")
    last = log[-1].get("output", {})
    if not isinstance(last, dict) or last.get("command") != "finish":
        raise ValueError("回放尚未结束或裁判未正常结束")
    has_actions = False
    for event in log:
        for slot, action in event.items():
            if slot.isdecimal():
                if not isinstance(action, dict) or int(slot) >= len(players):
                    raise ValueError("回放的行动或玩家序号无效")
                has_actions = True
    if not has_actions:
        raise ValueError("回放没有可识别的选手行动")
    return last


def parse_replay(html, mid):
    identity = re.search(r"""(?m)^[ \t]*(?:(?:var|let|const)\s+)?matchID\s*=\s*['"]([^'"]*)['"]""", html)
    if identity and identity[1] != mid:
        raise ValueError("回放与指定对局 ID 不一致")
    players = json_field(html, "playerNames")
    log = json_field(html, "_rawLogJSON")
    if isinstance(log, str):
        log = json.loads(log)
    last = validate_log(log, players)
    scores = last.get("content")
    seats = []
    for i, person in enumerate(players):
        name = person.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("回放缺少玩家名称")
        avatar = re.fullmatch(rf"/avatar/({ID})\.png", person.get("imgid") or "")
        pid = person.get("id")
        seats.append(dict(seat=i, name=name, account_id=avatar[1] if avatar else None,
                          player_id=pid if isinstance(pid, str) and re.fullmatch(ID, pid) else None,
                          score=scores.get(str(i)) if isinstance(scores, dict) else None,
                          bot_id=None, author=None, version=None))
    display = last.get("display")
    return dict(source=SITE + "/match/" + mid, match_id=mid, status="finished",
                judge_error=bool(last.get("error") or (isinstance(display, dict) and display.get("error"))),
                malformed_identity=any(p.get("id") not in (None, "") and row["player_id"] is None
                                       for p, row in zip(players, seats)),
                players=seats, initdata=json_field(html, "initdata", optional=True), log=log)
