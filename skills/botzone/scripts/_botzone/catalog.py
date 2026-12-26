"""Game catalog and leaderboard HTML tables."""

import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser

from . import ID, page

RANK_LINK = re.compile(rf"/game/ranklist/({ID})")
COPY_ID = re.compile(rf"""Botzone\.copy\(\s*['"]({ID})['"]""")


@dataclass
class Row:
    bot_id: str = ""
    copy_id: str = ""
    game_id: str = ""
    author_id: str = ""
    extension: str = ""
    open_source: object = None
    cells: list = field(default_factory=list)
    props: list = field(default_factory=list)


class Tables(HTMLParser):
    """Read text and IDs from table rows. Never execute scripts or onclick code."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.last_pages = {}
        self.page_link = None
        self.row = None
        self.in_cell = False
        self.ext = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "a":
            self.page_link = re.fullmatch(rf"/game/ranklist/({ID})\?page=([0-9]{{1,7}})", attr.get("href") or "")
        if tag == "tr":
            self.row = Row(bot_id=attr.get("data-botid", ""))
            self.in_cell = False
        elif self.row is not None:
            if tag in ("td", "th"):
                self.row.cells.append("")
                self.row.props.append(attr.get("itemprop"))
                self.in_cell = True
            elif tag == "a":
                author = re.fullmatch(rf"/account/({ID})", attr.get("href") or "")
                if author:
                    self.row.author_id = author[1]
                link = RANK_LINK.fullmatch(attr.get("href") or "")
                if link:
                    self.row.game_id = link[1]
            elif tag == "button" and attr.get("name") == "btnViewSource":
                self.row.open_source = "disabled" not in (attr.get("class") or "").split()
            elif tag == "span" and "ext" in (attr.get("class") or "").split():
                self.ext = True
            elif tag == "button" and "btnCopyID" in (attr.get("class") or "").split():
                match = COPY_ID.match(attr.get("onclick") or "")
                if match:
                    self.row.copy_id = match[1]

    def handle_data(self, data):
        if self.page_link and data.strip() == "»":
            self.last_pages[self.page_link[1]] = int(self.page_link[2])
        if self.in_cell and self.ext:
            self.row.extension = data.strip().lstrip(".")
        if self.in_cell:
            self.row.cells[-1] += data

    def handle_endtag(self, tag):
        if tag == "a":
            self.page_link = None
        if tag == "span":
            self.ext = False
        if tag in ("td", "th", "tr"):
            self.in_cell = False
        if tag == "tr" and self.row is not None:
            self.row.cells = [value.strip() for value in self.row.cells]
            self.rows.append(self.row)
            self.row = None


def fetch(path, *, last_pages=None):
    parser = Tables()
    parser.feed(page(path))
    parser.close()
    if last_pages is not None:
        last_pages.update(parser.last_pages)
    return parser.rows


def games(rows):
    catalog = []
    for row in rows:
        if row.game_id and row.props[:1] == ["name"]:
            name, _, label = row.cells[0].partition("(")
            game = {"game": name.strip(), "label": label.rstrip(")").strip(), "game_id": row.game_id}
            count = dict(zip(row.props, row.cells)).get("numberOfPlayers", "")
            bounds = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", count.strip())
            if bounds:
                game.update(min_players=int(bounds[1]), max_players=int(bounds[2] or bounds[1]))
            catalog.append(game)
    if not catalog:
        raise ValueError("未找到游戏列表，请检查站点是否可访问或网页结构是否改变。")
    return catalog


def key(name):
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())


def resolve(catalog, query):
    term = key(query)
    if not term:
        raise ValueError("请指定游戏名。")
    exact = [g for g in catalog if term in (key(g["game"]), key(g["label"]), g["game_id"])]
    if len(exact) == 1:
        return exact[0]
    choices = exact or [g for g in catalog if term in key(g["game"]) or term in key(g["label"])]
    if choices:
        names = "、".join(f"{g['game']} ({g['label']})" for g in choices)
        raise ValueError("请指定完整游戏名。候选游戏有 " + names)
    raise ValueError("没有匹配的游戏，请用 --list 查看游戏名。")


def select_game(query):
    return resolve(games(fetch("/games")), query)
