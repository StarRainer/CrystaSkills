"""Public match rows and independent replay checks for two online Bots."""

import re
from collections import Counter
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import urlencode

from . import ID, SITE, page, timestamp
from .catalog import key, select_game
from .replay import analyze


def score(text):
    return float(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None


class MatchTable(HTMLParser):
    def __init__(self, *, ladder=False):
        super().__init__()
        self.ladder = ladder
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
            if self.ladder and self.row is not None:
                raise ValueError("天梯对局表结构异常")
            self.cells = []
            self.row = {"players": []}
            self.player = None
            self.field = None
        if self.row is None:
            return
        if tag == "td":
            self.cells.append("")
        if tag == "a" and re.fullmatch(rf"/match/{ID}", href):
            mid = href.split("/")[-1]
            if self.ladder and self.row.get("match_id", mid) != mid:
                raise ValueError("同一行有多个天梯对局链接")
            self.row["match_id"] = mid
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
            match = re.fullmatch(rf"/game/ranklist/({ID})/({ID})", href)
            favorite = re.search(rf"AddFavoriteBot\([^,]*,\s*['\"]({ID})['\"]", a.get("onclick") or "")
            if self.ladder:
                author = re.fullmatch(rf"/account/({ID})", href)
                if author and self.player.setdefault("author_id", author[1]) != author[1]:
                    raise ValueError("同席账号不一致")
                if match and self.row.setdefault("game_id", match[1]) != match[1]:
                    raise ValueError("天梯对局游戏不一致")
            for bid in (match[2] if match else None, favorite[1] if favorite else None):
                if bid:
                    if self.ladder and self.player["bot_id"] not in (None, bid):
                        raise ValueError("同席 Bot ID 不一致")
                    self.player["bot_id"] = bid
                    if not self.ladder:
                        break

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
        if self.ladder and "match_id" not in self.row:
            raise ValueError("无法核实天梯对局链接")
        if self.ladder and not self.row["players"]:
            # Older tables may expose only a link. Do not infer a result or expose arbitrary cell text.
            self.row.update(date=None, status=None, source=SITE + "/match/" + self.row["match_id"])
            self.rows.append(self.row)
        elif "match_id" in self.row:
            if len(self.cells) < 3 or not self.row["players"]:
                raise ValueError("无法识别对局表格")
            for slot, player in enumerate(self.row["players"]):
                player["seat"] = slot
                player["name"] = player["name"].strip()
                player["author"] = player["author"].strip()
                version = player["version"].strip()
                player["version"] = int(version) if version.isdecimal() else None
                player["score"] = score(player["score"].strip())
            self.row.update(date=self.cells[0].strip(), status=self.cells[2].strip(),
                            source=SITE + "/match/" + self.row["match_id"])
            if not self.ladder:
                self.row["game"] = self.cells[1].strip()
            self.rows.append(self.row)
        self.row = self.player = self.field = None


def result_for(players, seat):
    if len(players) != 2 or any(p["score"] is None for p in players):
        return None
    delta = players[seat]["score"] - players[1 - seat]["score"]
    return "win" if delta > 0 else "loss" if delta < 0 else "draw"


def recent(args, reader=page, game=None):
    if game is None and args.game:
        game = select_game(args.game)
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
        table.feed(reader(path))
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
                match = not args.bot or args.bot == player["bot_id"] or (
                    not re.fullmatch(ID, args.bot) and key(args.bot) == key(player["name"]))
                if match and (args.version is None or args.version == player["version"]):
                    selected.append(player)
            if not selected:
                continue
            row["selfplay"] = len(row["players"]) == 2 and bool(row["players"][0]["bot_id"]) and (
                row["players"][0]["bot_id"] == row["players"][1]["bot_id"])
            row["ladder"] = "selfplay" if row["selfplay"] else "unknown"
            rows.append(row)
            if args.bot and not row["selfplay"] and row["status"] in ("已完成", "Finished", "Completed"):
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
            "next_before": next_before or table.cursor, "two_player_results": stats,
            "scope": "public_non_selfplay", "selfplay_count": sum(r["selfplay"] for r in rows)}


def for_version(info, pages, before=None):
    game = {k: info[k] for k in ("game_id", "game")}
    args = SimpleNamespace(bot=info["bot_id"], version=info["version"], pages=pages, before=before,
                           limit=10**9)
    return recent(args, page, game)


def verify_replay(row, info):
    """Bind the exact Bot and numeric version from the list when replay IDs are absent."""
    mid = row["match_id"]
    if not re.fullmatch(ID, mid) or row["game"] != info["game"]:
        raise ValueError("对局来源或游戏不符")
    result = analyze(page("/match/" + mid), mid)
    if result.get("malformed_identity"):
        raise ValueError("回放提供了格式无效的选手 ID")
    if len(row["players"]) != 2 or len(result["players"]) != 2 or row["status"] not in (
            "已完成", "Finished", "Completed"):
        raise ValueError("无法确认双人对局正常结束")
    found = []
    for seat, (expected, actual) in enumerate(zip(row["players"], result["players"])):
        if (expected["seat"] != seat or actual["seat"] != seat or expected["score"] is None
                or expected["score"] != actual["score"] or expected["version"] is None
                or not expected["bot_id"] or actual["name"] != "[{}]{}".format(expected["author"], expected["name"])):
            raise ValueError("回放与对局列表的身份、席位或比分不符")
        if expected["bot_id"] != info["bot_id"] and actual["player_id"] == info["version_id"]:
            raise ValueError("对手复制 ID 与目标版本冲突")
        if expected["bot_id"] == info["bot_id"]:
            if (expected["version"] != info["version"] or expected["name"] != info["name"]
                    or expected["author"] != info["author"]
                    or actual["player_id"] not in (None, info["version_id"])
                    or actual["account_id"] not in (None, info["author_id"])):
                raise ValueError("回放与指定的 Bot 或版本不符")
            found.append(seat)
    if not found:
        raise ValueError("缺少目标 Bot")
    result["version_source"] = ("replay" if all(result["players"][i]["player_id"] for i in found)
                                else "match_list_and_versions")
    result["seats"] = found
    return result
