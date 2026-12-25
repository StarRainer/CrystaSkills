"""Batch verification and two-player results for local AI series and public replays."""

import csv
import json
import math
import re
from collections import Counter, defaultdict

from . import ID, SITE, page
from .replay import analyze
from .series import outcome, restore


def selected(run_dir):
    plan = json.loads((run_dir / "lineup.json").read_text(encoding="utf8"))
    if "schema" in plan:
        restore(run_dir)
    entries, finished = {}, {}
    ranks = {b.get("rank"): b for b in plan["opponents"]}
    seen, occurrence = set(), Counter()
    for raw in (run_dir / "events.jsonl").read_text(encoding="utf8").splitlines():
        row = json.loads(raw)
        if row["event"] not in ("created", "finished"):
            continue
        seq, mid, seat = row["seq"], row["mid"], row["seat"]
        if not re.fullmatch(ID, mid) or seat not in (0, 1):
            raise ValueError("对局记录的 ID 或席位无效")
        if row["event"] == "created":
            if seq in entries or mid in seen:
                raise ValueError("对局记录重复")
            seen.add(mid)
            # Early logs used rank rather than the index into the frozen roster.
            bot = plan["opponents"][row["opponent"]] if "opponent" in row else ranks[row["rank"]]
            key = bot["copy_id"], seat
            occurrence[key] += 1
            entries[seq] = dict(seq=seq, mid=mid, seat=seat, bot=bot, pair=row.get("pair", occurrence[key]))
        else:
            if seq in finished or entries[seq]["mid"] != mid or entries[seq]["seat"] != seat:
                raise ValueError("终局记录与开局不一致")
            finished[seq] = row["score"]
    return plan, [dict(item, expected=finished.get(seq)) for seq, item in sorted(entries.items())]


def read_replay(mid, cache, offline):
    path = cache / (mid + ".json") if cache else None
    if path and path.is_file():
        r = json.loads(path.read_text(encoding="utf8"))
    elif offline:
        raise ValueError("无离线回放")
    else:
        r = analyze(page("/match/" + mid), mid)
    if r.get("malformed_identity"):
        raise ValueError("回放提供了格式无效的选手 ID")
    if r["match_id"] != mid or len(r["players"]) != 2:
        raise ValueError("对局或参与者数量不符")
    for seat, player in enumerate(r["players"]):
        if not isinstance(player["name"], str) or not player["name"].strip():
            raise ValueError("缺少可核对的选手名称")
        if type(player["actions"]) is not int:
            raise ValueError("缺少行动次数")
        for key in ("account_id", "player_id"):
            if player.get(key) is not None and not re.fullmatch(ID, player[key]):
                raise ValueError("选手 ID 无效")
        score = player["score"]
        if player["seat"] != seat or type(score) not in (int, float) or not math.isfinite(score):
            raise ValueError("席位或分数缺失")
        counts = player["verdicts"]
        if not isinstance(counts, dict) or any(type(n) is not int or n < 1 for n in counts.values()):
            raise ValueError("判定信息无效")
        if sum(counts.values()) != player["actions"]:
            raise ValueError("行动与判定数量不符")
    if not any(p["actions"] for p in r["players"]):
        raise ValueError("无可核实的行动")
    fields = ("name", "seat", "score", "actions", "verdicts", "account_id", "player_id")
    return {"match_id": mid, "players": [{k: p[k] for k in fields if k in p} for p in r["players"]]}


def check(item, replay, player_name, account):
    players = replay["players"]
    seat, bot = item["seat"], item["bot"]
    if seat is None:
        seats = [p["seat"] for p in players if p["name"] == player_name]
        if len(seats) != 1:
            raise ValueError("本地选手重名或未找到")
        seat = seats[0]
    me, other = players[seat], players[1 - seat]
    if player_name and player_name != me["name"]:
        raise ValueError("本地选手或颜色不匹配")
    identity = me.get("player_id") or me.get("account_id")
    if account and identity and identity != account:
        raise ValueError("账号不匹配")
    if not player_name and not (account and identity == account):
        raise ValueError("请指定 --player 核实本地选手")
    if bot and other["name"] != "[{}]{}".format(bot["author"], bot["name"]):
        raise ValueError("对手或作者不匹配")
    actual = other.get("player_id")
    if bot and actual and actual != bot["copy_id"]:
        raise ValueError("对手版本不匹配")
    if item.get("expected") == []:
        raise ValueError("平台记录为对局中止")
    scores = [p["score"] for p in players]
    if item.get("expected") is not None and scores != item["expected"]:
        raise ValueError("回放与已记录比分不符")
    flags = []
    for side, person in (("local", me), ("opponent", other)):
        flags.extend(side + ":" + code for code in person["verdicts"] if code != "OK")
    return dict(seat=seat, opponent=other["name"], rank=bot.get("rank") if bot else None,
                version=bot["version"] if bot else None, copy_id=bot["copy_id"] if bot else actual,
                version_source="replay" if actual else ("plan" if bot else "unknown"),
                result=outcome(scores, seat), score=scores, flags=flags,
                local_actions=me["actions"], opponent_actions=other["actions"])


def tally(rows):
    c = Counter(r["result"] for r in rows)
    return {"games": len(rows), "wins": c["win"], "draws": c["draw"], "losses": c["loss"],
            "win_rate": c["win"] / len(rows) if rows else None}


def split(items):
    return {"total": tally(items), "first": tally([r for r in items if r["seat"] == 0]),
            "second": tally([r for r in items if r["seat"] == 1])}


def breakdown(rows):
    return {"platform": split(rows), "clean": split([r for r in rows if not r["flags"]])}


def summarize(rows, game):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["opponent"], row["copy_id"], row["version"])].append(row)
    paired, paired_clean = [], []
    for group in groups.values():
        by_pair = defaultdict(list)
        for r in group:
            if r["pair"] is not None:
                by_pair[r["pair"]].append(r)
        for pair in by_pair.values():
            if len(pair) == 2 and {r["seat"] for r in pair} == {0, 1}:
                paired.extend(pair)
                if not any(r["flags"] for r in pair):
                    paired_clean.extend(pair)
    timeouts = {side: tally([r for r in rows if side + ":TLE" in r["flags"]])
                for side in ("local", "opponent")}
    conflicts = [r["seq"] for r in rows if ("local:TLE" in r["flags"] and r["result"] != "loss")
                 or ("opponent:TLE" in r["flags"] and r["result"] != "win")]
    return {"game": game, **breakdown(rows), "paired_platform": split(paired),
            "paired_clean": split(paired_clean), "timeouts": timeouts, "timeout_conflicts": conflicts,
            "anomalies": dict(Counter(flag for r in rows for flag in r["flags"])),
            "opponents": [dict(name=name, copy_id=cid, version=version, **breakdown(group))
                          for (name, cid, version), group in groups.items()]}


def markdown(data):
    def safe(value):
        return re.sub(r"([\\\x60*|_\[\]])", r"\\\1", str(value).replace("<", "&lt;").replace(">", "&gt;")
                      .replace("\r", " ").replace("\n", " "))

    def stat(row):
        return f"{row['wins']}/{row['draws']}/{row['losses']}"

    first, second = ("执黑", "执白") if data["game"] == "Amazons" else ("席位 0", "席位 1")
    lines = ["# 对局核验", "", f"共 {data['requested']} 局，核验通过 {len(data['matches'])} 局，"
             f"未纳入统计 {len(data['unverified'])} 局。比分按胜、和、负排列。", "",
             f"| 统计范围 | 合计 | {first} | {second} |", "|---|---|---|---|"]
    for title, scope in [("平台战绩（含超时）", "platform"), ("平台战绩（完整换色）", "paired_platform"),
                         ("双方判定正常", "clean"), ("完整换色且正常", "paired_clean")]:
        scores = " | ".join(stat(data[scope][s]) for s in ("total", "first", "second"))
        lines.append(f"| {title} | {scores} |")
    local, opponent = data["timeouts"]["local"], data["timeouts"]["opponent"]
    lines.extend(["", f"我方超时负 {local['losses']} 局，因对手超时胜 {opponent['wins']} 局，均计入平台战绩。"])
    if data["timeout_conflicts"]:
        lines.append("以下局次的超时判定和比分需复查，统计仍按平台比分计算。"
                     + "、".join(str(n) for n in data["timeout_conflicts"]))
    lines.extend(["", "仅统计已核验的双人终局。正常组仅供分析，要求所有回合判定均为 OK。"
                  "完整换色要求同一轮、同一对手版本的两个席位各有一局。正常换色组要求两局均正常。"
                  "未给出版本 ID 时仅按开局清单标注。旧日志按对同一版本各席位的第几次开局配对。", "",
                  "异常统计为 " + safe("、".join(f"{k} × {v}" for k, v in data["anomalies"].items()) or "无") + "。", "",
                  f"| 对手 | 版本 | 全部 | 正常 | 正常{first} | 正常{second} |", "|---|---|---|---|---|---|"])
    for bot in data["opponents"]:
        ver = bot["version"] if bot["version"] is not None else "—"
        lines.append(f"| {safe(bot['name'])} | {safe(ver)} | {stat(bot['platform']['total'])} "
                     f"| {stat(bot['clean']['total'])} | {stat(bot['clean']['first'])} | {stat(bot['clean']['second'])} |")
    lines.extend(["", "| 回放 | 对手 | 本地席位 | 结果 | 异常判定 |", "|---|---|---|---|---|"])
    for r in data["matches"]:
        labels = {"local:TLE": "我方超时", "opponent:TLE": "对手超时"}
        flags = safe("、".join(labels.get(f, f) for f in r["flags"]) or "—")
        result = {"win": "胜", "draw": "和", "loss": "负"}[r["result"]]
        lines.append(f"| [{r['seq']}]({r['url']}) | {safe(r['opponent'])} | {(first, second)[r['seat']]} "
                     f"| {result} | {flags} |")
    for r in data["unverified"]:
        lines.append(f"\n[未核验的第 {r['seq']} 局]({r['url']})，{safe(r['reason'])}。")
    return "\n".join(lines) + "\n"


def export(folder, report, replays):
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    (folder / ".gitignore").write_text("*\n", encoding="ascii")
    (folder / "results.md").write_text(markdown(report), encoding="utf8")
    (folder / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    with (folder / "matches.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ["seq", "mid", "opponent", "rank", "version", "copy_id", "version_source", "pair",
                  "seat", "score", "result", "flags", "local_actions", "opponent_actions", "url"]
        writer = csv.writer(stream)
        writer.writerow(fields)
        for r in report["matches"]:
            values = [str(r[key]) if r[key] is not None else "" for key in fields]
            writer.writerow(["'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s for s in values])
    (folder / "replays").mkdir()
    for mid, replay in replays.items():
        (folder / "replays" / (mid + ".json")).write_text(json.dumps(replay, ensure_ascii=False), encoding="utf8")


def report(args):
    if args.series:
        plan, entries = selected(args.series)
        cache = args.cache or args.series / "replays"
        game, account = plan.get("game") or args.game, plan.get("account_id")
        if args.game and args.game != game:
            raise ValueError("游戏与对战计划不一致")
    else:
        if not args.player or len(set(args.ids)) != len(args.ids):
            raise ValueError("按对局 ID 核验时必须指定 --player 且 ID 不可重复")
        entries = [dict(mid=m, seq=i, seat=None, bot=None, pair=None) for i, m in enumerate(args.ids, 1)]
        game, account, cache = args.game, None, args.cache
    if not args.player and not account:
        raise ValueError("旧记录请指定 --player 核实本地选手")
    accepted, rejected, replays = [], [], {}
    for item in entries:
        mid = item["mid"]
        base = dict(seq=item["seq"], mid=mid, pair=item["pair"], url=SITE + "/match/" + mid)
        try:
            replay = read_replay(mid, cache, args.offline)
            row = check(item, replay, args.player, account)
        except (ValueError, OverflowError, OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
            reason = str(exc) if type(exc) is ValueError else "数据缺失或格式错误"
            rejected.append(dict(base, reason=reason))
            continue
        accepted.append({**base, **row})
        replays[mid] = replay
    data = {**summarize(accepted, game), "requested": len(entries), "matches": accepted, "unverified": rejected}
    data["origin"] = (dict(kind="localai_series", account_id=account,
                           game_id=plan.get("game_id"), engine_sha256=plan.get("engine_sha256"))
                      if args.series else dict(kind="public_ids"))
    if args.out:
        export(args.out, data, replays)
    return data
