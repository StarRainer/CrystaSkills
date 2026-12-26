"""Parse Botzone account listings and fetch an authorized source version."""

import hashlib
import json
import re
from html.parser import HTMLParser

from . import ID, SITE, get, page
from .versions import parse_versions


class Profiles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.bots = []
        self.current = None
        self.field = None
        self.version_para = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "a" and "botlistitem" in classes:
            if not any(k in a for k in ("data-gameid", "data-botid", "data-id")):
                return  # Empty template on the authenticated management page.
            if a.get("data-opensrc") not in (None, "true", "false"):
                raise ValueError("无法识别 Bot 源码可见性")
            self.current = {
                "bot_id": a.get("data-botid") or a.get("data-id") or "", "game_id": a["data-gameid"],
                "open_source": {"true": True, "false": False}.get(a.get("data-opensrc")),
                "simple_io": {"true": True, "false": False}.get(a.get("data-simpleio")),
                "persistent": {"true": True, "false": False}.get(a.get("data-enablekeeprunning")),
                "extension": a.get("data-ext"), "name": "", "description": "", "version": "",
            }
        if self.current is None:
            return
        if tag == "p" and "botversion" in classes:
            self.version_para = True
        if a.get("itemprop") in ("name", "description", "version"):
            self.field = (tag, a["itemprop"])
        elif tag == "h4":
            self.field = (tag, "name")
        elif tag == "p" and "botdesc" in classes:
            self.field = (tag, "description")
        elif tag == "span" and self.version_para:
            self.field = (tag, "version")

    def handle_data(self, data):
        if self.current and self.field:
            self.current[self.field[1]] += data

    def handle_endtag(self, tag):
        if tag in ("p", "a"):
            self.version_para = False
        if self.field and tag == self.field[0]:
            self.field = None
        if tag == "a" and self.current:
            bot = self.current
            if (not re.fullmatch(ID, bot["bot_id"]) or not re.fullmatch(ID, bot["game_id"] or "")
                    or not bot["name"].strip()):
                raise ValueError("无法识别 Bot 列表")
            bot["name"] = bot["name"].strip()
            bot["version"] = int(bot["version"]) if bot["version"].strip() else None
            self.bots.append(bot)
            self.current = self.field = None


def inventory(html):
    parser = Profiles()
    parser.feed(html)
    parser.close()
    if not parser.bots and ('id="games"' not in html or "data-botid=" in html):
        raise ValueError("未识别个人 Bot 列表，请检查账号、登录状态或页面结构")
    return parser.bots


def check_listing(bots, live):
    rows = [b for b in bots if b["bot_id"] == live["bot_id"]]
    if len(rows) != 1:
        raise ValueError("无法唯一确定本人 Bot")
    row = rows[0]
    for field, detail in (("name", "name"), ("game_id", "game_id"), ("version", "version"),
                          ("open_source", "open_source"), ("extension", "latest_extension"),
                          ("simple_io", "simple_io"), ("persistent", "persistent")):
        if row[field] is not None and row[field] != live[detail]:
            raise ValueError("本人列表和版本详情不一致，请稍后重新核实")


def profile(account=None):
    path = f"/account/{account}" if account else "/mybots"
    return SITE + path, inventory(page(path, private=not account))


def details(bot_id, private):
    path = "/mybots/detail/" + bot_id
    if not private:
        return parse_versions(bot_id, json.loads(page(path, False)))
    from .session import Session
    client = Session()
    listing = client.html("/mybots")
    account = client.identity(listing)["account_id"]
    rows = [b for b in inventory(listing) if b["bot_id"] == bot_id]
    if len(rows) != 1:
        raise ValueError("目标不在当前账号的个人 Bot 列表中")
    info = parse_versions(bot_id, json.loads(client.fetch(path)[0]))
    if (info["author_id"] != account or info["deleted"] is not False or not info["versions"]
            or any(info[k] != rows[0][k] for k in ("name", "game_id", "open_source"))
            or len(info["versions"]) - 1 != rows[0]["version"]):
        raise ValueError("本人列表、作者或版本不符，停止导出")
    return info


def download(info, item, private, *, client=None):
    if not (info["open_source"] or private):
        raise ValueError("此 Bot 未公开源码。自己的 Bot 可使用 --private")
    bot_id, number = info["bot_id"], item["version"]
    path = f"/mybots/viewsrc/{bot_id}/{number}?download=true"
    raw, headers = client.fetch(path) if client else get(path, private)
    filename = headers.get_filename() or ""
    suffix = re.fullmatch(re.escape(item["version_id"]) + r"\.([A-Za-z0-9_+-]{1,16})", filename)
    if not suffix or not raw or headers.get_content_type() in ("text/html", "application/json"):
        raise ValueError("下载响应与预期版本不符，请核对源码可见性和登录状态")
    digest = hashlib.sha256(raw).hexdigest()
    return raw, {**item, "bytes": len(raw), "extension": suffix[1],
                 "sha256": digest, "source": SITE + path}
