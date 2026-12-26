"""Public match rows and independent replay checks for two online Bots."""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode

from . import ID, SITE, RateLimited, page, timestamp
from .catalog import key
from .replay import parse_replay


def score(text):
    return float(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None


def match_status(value):
    """Keep stable public values separate from the platform's localized labels."""
    label = (value or "").strip().casefold()
    if label in ("已完成", "finished", "completed"):
        return "finished"
    if label in ("进行中", "running", "in progress"):
        return "running"
    return "unknown"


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
        if tag == "a" and href.startswith("/globalmatchlist?"):
            values = parse_qs(href.partition("?")[2]).get("startid", [])
            if len(values) == 1 and re.fullmatch(ID, values[0]):
                self.cursor = values[0]
        if tag == "tr":
            if self.ladder and self.row is not None:
                raise ValueError("Unexpected ladder history table format.")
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
            if self.row.get("match_id", mid) != mid:
                raise ValueError("Multiple match links in one row.")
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
                    raise ValueError("Conflicting accounts for the same seat.")
                if match and self.row.setdefault("game_id", match[1]) != match[1]:
                    raise ValueError("The ladder match lists conflicting games.")
            for bid in (match[2] if match else None, favorite[1] if favorite else None):
                if bid:
                    if self.ladder and self.player["bot_id"] not in (None, bid):
                        raise ValueError("Conflicting Bot IDs for the same seat.")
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
            raise ValueError("Could not verify the ladder match link.")
        if self.ladder and not self.row["players"]:
            # Older tables may expose only a link. Do not infer a result or expose arbitrary cell text.
            self.row.update(date=None, status=None, source=SITE + "/match/" + self.row["match_id"])
            self.rows.append(self.row)
        elif "match_id" in self.row:
            if len(self.cells) < 3 or not self.row["players"]:
                raise ValueError("Could not parse the match table.")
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
                raw = self.row["status"]
                self.row.update(game=self.cells[1].strip(), raw_status=raw, status=match_status(raw))
            self.rows.append(self.row)
        self.row = self.player = self.field = None


def result_for(players, seat):
    if len(players) != 2 or any(p["score"] is None for p in players):
        return None
    delta = players[seat]["score"] - players[1 - seat]["score"]
    return "win" if delta > 0 else "loss" if delta < 0 else "draw"


def public_table(reader, before=None, game=None):
    params = {}
    if before:
        params["startid"] = before
    if game:
        params["game"] = game["game_id"]
    path = "/globalmatchlist" + ("?" + urlencode(params) if params else "")
    table = MatchTable()
    table.feed(reader(path))
    table.close()
    if table.row is not None or not table.rows:
        raise ValueError("Could not read the public match list.")
    return table, SITE + path


def recent(count, reader, *, game=None, bot=None, version=None, before=None, pages=None):
    """Page through public matches. A sparse Bot filter can resume from the last scanned page."""
    rows, urls, seen, cursors = [], [], set(), set()
    cursor = before
    reason = warning = None
    while True:
        cursors.add(cursor)
        try:
            table, source = public_table(reader, cursor, game)
        except (ValueError, OSError) as exc:
            if not urls or count is None:
                raise
            reason = "rate_limited" if isinstance(exc, RateLimited) else "interrupted"
            warning = "Could not read the next page of matches." if isinstance(exc, OSError) else str(exc)
            break
        urls.append(source)
        for index, row in enumerate(table.rows):
            mid = row["match_id"]
            if mid == before or mid in seen:
                continue
            seen.add(mid)
            if game and key(row["game"]) != key(game["game"]):
                raise ValueError("The match does not belong to the requested game.")
            if bot and not any(p["bot_id"] == bot and (version is None or version == p["version"])
                               for p in row["players"]):
                continue
            players = row["players"]
            row["selfplay"] = (len(players) == 2 and bool(players[0]["bot_id"])
                               and players[0]["bot_id"] == players[1]["bot_id"])
            rows.append(row)
            if len(rows) == count:
                # The page may contain more matches than requested. Resume at the last returned row.
                cursor = mid if index + 1 < len(table.rows) or table.cursor else None
                reason = "count"
                break
        if reason:
            break
        cursor = table.cursor
        if not cursor:
            reason = "end"
            break
        if cursor in cursors:
            cursor, reason = None, "repeated_cursor"
            break
        if pages is not None and len(urls) >= pages:
            reason = "scan_limit"
            break
    return dict(sources=urls, fetched_at=timestamp(), requested=count, scanned=len(seen), returned=len(rows),
                matches=rows, next_before=cursor, stop_reason=reason, warning=warning)


def for_version(info, pages):
    return recent(None, page, game=info, bot=info["bot_id"], version=info["version"], pages=pages)


def verify_replay(row, info):
    """Bind the exact Bot and numeric version from the list when replay IDs are absent."""
    mid = row["match_id"]
    if not re.fullmatch(ID, mid) or row["game"] != info["game"]:
        raise ValueError("The match source or game does not match.")
    result = parse_replay(page("/match/" + mid), mid)
    if result.get("malformed_identity"):
        raise ValueError("The replay contains an invalid player ID.")
    if len(row["players"]) != 2 or len(result["players"]) != 2 or match_status(row["status"]) != "finished":
        raise ValueError("Could not verify that the two-player match finished normally.")
    found = []
    for seat, (expected, actual) in enumerate(zip(row["players"], result["players"])):
        if (expected["seat"] != seat or actual["seat"] != seat or expected["score"] is None
                or expected["score"] != actual["score"] or expected["version"] is None
                or not expected["bot_id"] or actual["name"] != "[{}]{}".format(expected["author"], expected["name"])):
            raise ValueError("The replay and match list disagree on identity, seats or scores.")
        if expected["bot_id"] != info["bot_id"] and actual["player_id"] == info["version_id"]:
            raise ValueError("The opponent's version ID conflicts with the target version.")
        if expected["bot_id"] == info["bot_id"]:
            if (expected["version"] != info["version"] or expected["name"] != info["name"]
                    or expected["author"] != info["author"]
                    or actual["player_id"] not in (None, info["version_id"])
                    or actual["account_id"] not in (None, info["author_id"])):
                raise ValueError("The replay does not match the specified Bot or version.")
            found.append(seat)
    if not found:
        raise ValueError("Missing target Bot.")
    result["seats"] = found
    return result
