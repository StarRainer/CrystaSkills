"""Inspect authorized Botzone versions and compare or export source files."""

import argparse
import difflib
import hashlib
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import ID, SITE, get, object_id, page, run, timestamp
from _botzone.catalog import key, select_game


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
            self.current = {
                "bot_id": a.get("data-botid") or a.get("data-id") or "", "game_id": a["data-gameid"],
                "open_source": a.get("data-opensrc") == "true",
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
            if not re.fullmatch(ID, bot["bot_id"]) or not bot["name"].strip():
                raise ValueError("无法识别 Bot 列表")
            bot["name"] = bot["name"].strip()
            bot["version"] = int(bot["version"]) if bot["version"].strip() else None
            self.bots.append(bot)
            self.current = self.field = None


def profile(account=None):
    path = f"/account/{account}" if account else "/mybots"
    html = page(path, private=not account)
    parser = Profiles()
    parser.feed(html)
    parser.close()
    if not parser.bots and ('id="games"' not in html or "data-botid=" in html):
        raise ValueError("未识别个人 Bot 列表，请检查账号、登录状态或页面结构")
    return SITE + path, parser.bots


def details(bot_id, private):
    if private and bot_id not in {b["bot_id"] for b in profile()[1]}:
        raise ValueError("目标不在当前账号的个人 Bot 列表中")
    path = "/mybots/detail/" + bot_id
    result = json.loads(page(path, private))
    bot = result.get("bot") or {}
    if not result.get("success") or bot.get("_id") != bot_id:
        raise ValueError("Bot 不存在、不可见或登录已失效")
    latest = bot.get("last_version_update_at")
    items = bot["versions"]
    versions = []
    for number, item in enumerate(items):
        if not re.fullmatch(ID, item["_id"]) or item.get("ver", number) != number:
            raise ValueError("版本 ID 或顺序异常")
        versions.append({
            "version": number, "version_id": item["_id"], "description": item.get("desc", ""),
            "disabled": item.get("disabled"), "extension": item.get("extension"),
            "updated_at": item.get("updated_at") or (latest if number == len(items) - 1 else None),
        })
    return {"bot_id": bot_id, "name": bot["name"], "author": bot["user"]["name"],
            "game_id": bot["game"]["_id"], "game": bot["game"].get("name"),
            "open_source": bot.get("opensource") is True, "latest_extension": bot.get("extension"),
            "versions": versions, "source": SITE + path, "fetched_at": timestamp()}


def find_version(info, query):
    rows = info["versions"]
    if query == "latest" and rows:
        return rows[-1]
    for item in rows:
        if query in (str(item["version"]), item["version_id"]):
            return item
    raise ValueError(f"未找到版本 {query!r}")


def download(info, item, private):
    if not (info["open_source"] or private):
        raise ValueError("此 Bot 未公开源码。自己的 Bot 可使用 --private")
    bot_id, number = info["bot_id"], item["version"]
    path = f"/mybots/viewsrc/{bot_id}/{number}?download=true"
    raw, headers = get(path, private)
    filename = headers.get_filename() or ""
    suffix = re.fullmatch(re.escape(item["version_id"]) + r"\.([A-Za-z0-9_+-]{1,16})", filename)
    if not suffix or not raw or headers.get_content_type() in ("text/html", "application/json"):
        raise ValueError("下载响应与预期版本不符，请核对源码可见性和登录状态")
    digest = hashlib.sha256(raw).hexdigest()
    return raw, {**item, "bytes": len(raw), "extension": suffix[1],
                 "sha256": digest, "source": SITE + path}


def text_source(raw):
    if b"\0" in raw:
        raise ValueError("二进制或压缩源码请用 --out 保存，不自动解包")
    return raw.decode("utf-8-sig")


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)
    return str(path.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="个人或公开账号 Bot 列表")
    who = listing.add_mutually_exclusive_group(required=True)
    who.add_argument("--mine", action="store_true")
    who.add_argument("--account", type=object_id)
    listing.add_argument("--game")
    listing.add_argument("--name")
    for name in ("versions", "source", "diff", "export"):
        p = sub.add_parser(name)
        p.add_argument("bot_id", type=object_id)
        p.add_argument("--private", action="store_true", help="仅对自己名下的 Bot 使用已配置的会话")
        if name == "versions":
            p.add_argument("--version")
        if name == "source":
            p.add_argument("version")
            p.add_argument("--out", type=Path)
        if name == "diff":
            p.add_argument("old")
            p.add_argument("new")
            p.add_argument("--out", type=Path)
        if name == "export":
            p.add_argument("--dir", required=True, type=Path)
            choose = p.add_mutually_exclusive_group(required=True)
            choose.add_argument("--versions", nargs="+")
            choose.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if args.action == "list":
        url, bots = profile(args.account)
        if args.game:
            game = select_game(args.game)
            bots = [b for b in bots if b["game_id"] == game["game_id"]]
        if args.name:
            bots = [b for b in bots if key(b["name"]) == key(args.name)]
        return {"source": url, "fetched_at": timestamp(), "bots": bots}

    info = details(args.bot_id, args.private)
    if args.action == "versions":
        if args.version is not None:
            info["versions"] = [find_version(info, args.version)]
        return info

    def fetch(version):
        return download(info, find_version(info, version), args.private)

    if args.action == "source":
        raw, meta = fetch(args.version)
        if args.out:
            meta["path"] = save(args.out, raw)
        else:
            meta["code"] = text_source(raw)
        return {"bot_id": args.bot_id, **meta}
    if args.action == "diff":
        old, a = fetch(args.old)
        new, b = fetch(args.new)
        lines = [text_source(data).splitlines() for data in (old, new)]
        delta = "\n".join(difflib.unified_diff(*lines, f"v{a['version']}", f"v{b['version']}", lineterm=""))
        result = {"bot_id": args.bot_id, "old": a, "new": b, "identical_bytes": old == new}
        if args.out:
            result["path"] = save(args.out, delta.encode("utf8"))
        else:
            result.update(diff=delta[:30000], truncated=len(delta) > 30000)
        return result

    items = info["versions"] if args.all else [find_version(info, v) for v in args.versions]
    base = args.dir / args.bot_id
    if not info["open_source"] and not args.private:
        raise ValueError("此 Bot 未公开源码。自己的 Bot 可使用 --private")
    base.mkdir(parents=True, exist_ok=False)
    files = []
    for number in dict.fromkeys(item["version"] for item in items):
        raw, meta = fetch(str(number))
        path = base / f"v{number}.{meta['extension']}"
        meta["path"] = save(path, raw)
        files.append(meta)
        save(base / f"v{number}.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf8"))
    return {"bot_id": args.bot_id, "files": files}


if __name__ == "__main__":
    sys.exit(run(main))
