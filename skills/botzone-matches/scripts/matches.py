"""Read public match lists and replay logs without running page scripts."""

import argparse
import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from statistics import median
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import ID, SITE, object_id, page, positive, run, timestamp
from _botzone.catalog import key, select_game


def score(text):
    return float(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None


class MatchTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = self.player = self.field = self.cursor = None
        self.cells = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        href = a.get("href") or ""
        css = (a.get("class") or "").split()
        if tag == "a" and href.startswith("/globalmatchlist?startid="):
            m = re.match(rf"/globalmatchlist\?startid=({ID})(?:&|$)", href)
            if m:
                self.cursor = m[1]
        if tag == "tr":
            self.cells = []
            self.row = {"players": []}
            self.player = None
            self.field = None
        if self.row is None:
            return
        if tag == "td":
            self.cells.append("")
        if tag == "a" and re.fullmatch(rf"/match/{ID}", href):
            self.row["match_id"] = href.split("/")[-1]
        if tag == "div" and "matchresult" in css:
            self.player = {"name": "", "author": "", "score": "", "version": "", "bot_id": None}
            self.row["players"].append(self.player)
        if self.player is None:
            return
        if "score" in css:
            self.field = (tag, "score")
        elif "botname" in css or "username" in css:
            self.field = (tag, "name")
        elif "version" in css:
            self.field = (tag, "version")
        elif "smallusername" in css:
            self.field = (tag, "author")
        if tag == "a":
            match = re.fullmatch(rf"/game/ranklist/{ID}/({ID})", href)
            favorite = re.search(rf"AddFavoriteBot\([^,]*,\s*['\"]({ID})['\"]", a.get("onclick") or "")
            if match or favorite:
                self.player["bot_id"] = (match or favorite)[1]

    def handle_data(self, text):
        if self.row is None:
            return
        if self.cells:
            self.cells[-1] += text
        if self.field:
            self.player[self.field[1]] += text

    def handle_endtag(self, tag):
        if self.field and tag == self.field[0]:
            self.field = None
        if tag != "tr" or self.row is None:
            return
        if "match_id" in self.row:
            if len(self.cells) < 3 or not self.row["players"]:
                raise ValueError("无法识别对局表格")
            for slot, player in enumerate(self.row["players"]):
                player["seat"] = slot
                player["name"] = player["name"].strip()
                player["author"] = player["author"].strip()
                version = player["version"].strip()
                player["version"] = int(version) if version.isdecimal() else None
                player["score"] = score(player["score"].strip())
            self.row.update(date=self.cells[0].strip(), game=self.cells[1].strip(),
                            status=self.cells[2].strip(), source=SITE + "/match/" + self.row["match_id"])
            self.rows.append(self.row)
        self.row = self.player = self.field = None


def result_for(players, seat):
    if len(players) != 2 or any(p["score"] is None for p in players):
        return None
    delta = players[seat]["score"] - players[1 - seat]["score"]
    return "win" if delta > 0 else "loss" if delta < 0 else "draw"


def recent(args):
    game = select_game(args.game) if args.game else None
    rows, urls, seen = [], [], set()
    cursor = args.before
    by_bot = {}
    next_before = None
    for _ in range(args.pages):
        params = {}
        if cursor:
            params["startid"] = cursor
        if game:
            params["game"] = game["game_id"]
        path = "/globalmatchlist" + ("?" + urlencode(params) if params else "")
        table = MatchTable()
        table.feed(page(path))
        table.close()
        urls.append(SITE + path)
        if not table.rows and not rows:
            raise ValueError("该页无可识别的回放，无法确认比赛数据")
        for row in table.rows:
            if row["match_id"] in seen:
                continue
            seen.add(row["match_id"])
            if game and key(row["game"]) != key(game["game"]):
                raise ValueError("返回的对局与请求的游戏不符")
            selected = []
            for player in row["players"]:
                match = not args.bot or args.bot == player["bot_id"] or key(args.bot) == key(player["name"])
                if match and (args.version is None or args.version == player["version"]):
                    selected.append(player)
            if not selected:
                continue
            rows.append(row)
            if args.bot and row["status"] in ("已完成", "Finished", "Completed"):
                for p in selected:
                    if p["version"] is None:
                        continue
                    result = result_for(row["players"], p["seat"])
                    if result:
                        label = (p["bot_id"], p["author"], p["name"], p["version"])
                        by_bot.setdefault(label, Counter())[result] += 1
            if len(rows) == args.limit:
                next_before = row["match_id"]
                break
        if len(rows) == args.limit or not table.cursor or cursor == table.cursor:
            break
        cursor = table.cursor
    stats = [{"bot_id": i, "author": a, "name": b, "version": v,
              "wins": c["win"], "draws": c["draw"], "losses": c["loss"]}
             for (i, a, b, v), c in by_bot.items()]
    return {"sources": urls, "fetched_at": timestamp(), "requested": args.limit,
            "scanned": len(seen), "returned": len(rows), "matches": rows,
            "next_before": next_before or table.cursor, "two_player_results": stats}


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
        summary.append({"seat": i, "name": person["name"], "actions": len(moves),
                        "score": scores.get(str(i)) if isinstance(scores, dict) else None,
                        "verdicts": dict(Counter(str(m["verdict"]) for m in moves)),
                        "timed_actions": len(times), "median_ms": median(times) if times else None,
                        "max_ms": max(times) if times else None})
    result = {"source": SITE + "/match/" + mid, "match_id": mid, "fetched_at": timestamp(),
              "players": summary, "actions": len(turns)}
    if include_turns or debug:
        result["turns"] = turns
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="查询公开对局")
    listing.add_argument("--game")
    listing.add_argument("--bot", help="Bot ID 或完整名称")
    listing.add_argument("--version", type=int)
    listing.add_argument("--before", type=object_id, help="从该对局向过去翻页")
    listing.add_argument("--limit", type=positive, default=10)
    listing.add_argument("--pages", type=positive, default=1, help="最多扫描的页数")
    replay = sub.add_parser("replay", help="解析一场对局")
    replay.add_argument("match_id", type=object_id)
    replay.add_argument("--turns", action="store_true")
    replay.add_argument("--debug", action="store_true", help="包含各回合公开调试信息")
    args = parser.parse_args()
    if args.action == "replay":
        return analyze(page("/match/" + args.match_id), args.match_id, args.turns, args.debug)
    if args.version is not None and (not args.bot or args.version < 0):
        parser.error("--version 需要 --bot 和非负版本号")
    return recent(args)


if __name__ == "__main__":
    sys.exit(run(main))
