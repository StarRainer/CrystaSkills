"""Read Botzone's manual ladder form without evaluating page scripts."""

import re

from . import ID
from .forms import FormParser


def require(condition):
    if not condition:
        raise ValueError("Could not verify the manual challenge form. Check permissions, quota and page structure.")


def counts(value):
    match = re.fullmatch(r"([0-9]+)\s*/\s*([0-9]+)", value)
    require(match)
    return int(match[1]), int(match[2])


class RankMatch(FormParser):
    """Accept only the site's selected player and explicit selectable rows."""

    def __init__(self, me):
        super().__init__()
        self.me = me
        self.active = self.table = self.done = self.header = self.submit = False
        self.row = self.field = self.label = None
        self.cell = False
        self.cells = []
        self.info = {}
        self.rows = {}

    def handle_starttag(self, tag, attrs):
        a = self.attributes(tag, attrs)
        css = (a.get("class") or "").split()
        if tag == "form":
            require(not self.active)
            if a.get("id") == "frmRankMatch":
                require(not self.done)
                self.active = True
        if not self.active:
            return
        if tag == "span" and not self.table:
            if "pull-left" in css:
                self.field = ("span", "label")
                self.label = ""
            elif "pull-right" in css and self.label:
                require(self.label not in self.info)
                self.field = ("span", self.label)
                self.info[self.label] = ""
        if a.get("data-submitform") == "#frmRankMatch":
            self.submit = "disabled" not in css and "disabled" not in a
        if tag == "table":
            require(not self.table and not self.header and a.get("id") == "tabBots")
            self.table = True
        if tag == "input":
            require(self.row is not None and a.get("type") == "checkbox" and a.get("value") == "true")
            require("bot_id" not in self.row and re.fullmatch(ID, a.get("name") or ""))
            self.row.update(bot_id=a["name"], checked="checked" in a)
            self.row["disabled"] |= "disabled" in a
        if not self.table:
            return
        if tag == "tr":
            require(self.row is None)
            self.row = dict(disabled="disabled" in css, selected="selected" in css)
            self.cells = []
        if self.row is None:
            return
        if tag in ("td", "th"):
            self.cells.append("")
            self.cell = True
        if tag == "a" and "smallusername" in css:
            match = re.fullmatch(rf"/account/({ID})", a.get("href") or "")
            require(match and "author_id" not in self.row)
            self.row.update(author_id=match[1], author="")
            self.field = ("a", "author")
        elif tag == "a" and "botname" in css:
            require("name" not in self.row)
            self.row["name"] = ""
            self.field = ("a", "name")
        elif tag == "span" and "version" in css:
            require("badge" not in self.row)
            self.row["badge"] = ""
            self.field = ("span", "badge")
        elif tag == "a" and "rank" in css:
            require("link" not in self.row)
            self.row["link"] = a.get("href")

    def handle_data(self, data):
        if self.row is not None and self.cells and self.cell:
            self.cells[-1] += data
        if self.field:
            key = self.field[1]
            if self.row is not None:
                self.row[key] += data
            elif key == "label":
                self.label += data
            else:
                self.info[key] += data

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if not self.active:
            return
        if self.field and self.field[0] == tag:
            if self.field[1] == "label":
                self.label = self.label.strip()
            elif not self.table:
                self.label = None
            self.field = None
        if tag in ("td", "th"):
            self.cell = False
        if tag == "tr" and self.table:
            require(self.row is not None)
            cells = [cell.strip() for cell in self.cells]
            if not self.header:
                require(cells[:2] == ["Bot 名", "排名分"] and "bot_id" not in self.row)
                self.header = True
            else:
                self.finish_row(cells)
            self.row = None
        if tag == "table":
            require(self.row is None and self.table)
            self.table = False
        if tag == "form":
            require(not self.table)
            self.active = False
            self.done = True

    def finish_row(self, cells):
        row = self.row
        bid = row.get("bot_id")
        require(bid and bid not in self.rows and len(cells) == 5)
        require(row.pop("link", None) == f"/game/ranklist/{self.me['game_id']}/{bid}")
        require(re.fullmatch(r"-?[0-9]{1,9}(?:\.[0-9]+)?", cells[1]) and cells[3].isdecimal())
        require(row.pop("badge", "").strip() == cells[3])
        require(row.pop("checked") == row.pop("selected") == (bid == self.me["bot_id"]))
        for key in ("name", "author"):
            require(row.get(key, "").strip())
            row[key] = row[key].strip()
        row.update(score=float(cells[1]), version=int(cells[3]))
        self.rows[bid] = row

    def parse(self, html):
        self.feed(html)
        self.close()
        me = self.me
        own = self.rows.get(me["bot_id"])
        require(self.done and self.header and own and own["disabled"])
        require(all(own[k] == me[k] for k in ("author_id", "name", "version")))
        require(abs(own["score"] - me["score"]) <= 0.00501)
        info = {k: v.strip() for k, v in self.info.items()}
        require(info.get("游戏") == me["game"] and info.get("Bot 名") == me["name"]
                and info.get("Bot 最新版本") == str(me["version"]))
        used, limit = counts(info.get("今日使用次数", ""))
        selected, seats = counts(info.get("已经选取的 Bot 数目", ""))
        require(selected == 1 and used <= limit)
        if seats != 2:
            raise ValueError("Manual ladder challenges currently support only two players.")
        choices = [r for r in self.rows.values() if not r["disabled"] and r["author_id"] != me["author_id"]]
        if used == limit:
            reason = "quota_exhausted"
        elif not self.submit:
            reason = "unavailable"
        else:
            reason = None if choices else "empty"
        return dict(quota=dict(used=used, limit=limit, remaining=limit - used),
                    candidates=[] if reason else choices, reason=reason)
