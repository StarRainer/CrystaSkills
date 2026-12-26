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
                raise ValueError("Could not determine source visibility.")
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
                raise ValueError("Could not parse the Bot list.")
            bot["name"] = bot["name"].strip()
            bot["version"] = int(bot["version"]) if bot["version"].strip() else None
            self.bots.append(bot)
            self.current = self.field = None


def inventory(html):
    parser = Profiles()
    parser.feed(html)
    parser.close()
    if not parser.bots and ('id="games"' not in html or "data-botid=" in html):
        raise ValueError("Could not read your Bot list. Check the account, login and page structure.")
    return parser.bots


def check_listing(bots, live):
    rows = [b for b in bots if b["bot_id"] == live["bot_id"]]
    if len(rows) != 1:
        raise ValueError("Could not identify a unique Bot in your account.")
    row = rows[0]
    for field, detail in (("name", "name"), ("game_id", "game_id"), ("version", "version"),
                          ("open_source", "open_source"), ("extension", "latest_extension"),
                          ("simple_io", "simple_io"), ("persistent", "persistent")):
        if row[field] is not None and row[field] != live[detail]:
            raise ValueError("Your Bot list and version details disagree. Check again later.")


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
        raise ValueError("The target is missing from your Bot list.")
    info = parse_versions(bot_id, json.loads(client.fetch(path)[0]))
    if (info["author_id"] != account or info["deleted"] is not False or not info["versions"]
            or any(info[k] != rows[0][k] for k in ("name", "game_id", "open_source"))
            or len(info["versions"]) - 1 != rows[0]["version"]):
        raise ValueError("The listing, owner or version does not match. Export stopped.")
    return info


def download(info, item, private, *, client=None):
    if not (info["open_source"] or private):
        raise ValueError("This Bot's source is private. Use --private for a Bot you own.")
    bot_id, number = info["bot_id"], item["version"]
    path = f"/mybots/viewsrc/{bot_id}/{number}?download=true"
    raw, headers = client.fetch(path) if client else get(path, private)
    filename = headers.get_filename() or ""
    suffix = re.fullmatch(re.escape(item["version_id"]) + r"\.([A-Za-z0-9_+-]{1,16})", filename)
    if not suffix or not raw or headers.get_content_type() in ("text/html", "application/json"):
        raise ValueError("The download does not match the expected version. Check visibility and login status.")
    digest = hashlib.sha256(raw).hexdigest()
    return raw, {**item, "bytes": len(raw), "extension": suffix[1],
                 "sha256": digest, "source": SITE + path}
