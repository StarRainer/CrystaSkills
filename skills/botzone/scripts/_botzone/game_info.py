"""Read official game material as inert text. Never evaluate page scripts."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from . import SITE, WIKI, RateLimited, page, wiki_page
from .catalog import RANK_LINK, key
from .session import Session


class Article(HTMLParser):
    """Read the game's description or the Wiki article, preserving preformatted code."""

    headings = ("h1", "h2", "h3", "h4", "h5", "h6")
    paragraphs = ("p", "li", "tr", "blockquote") + headings

    def __init__(self, wiki=False):
        super().__init__()
        self.wiki = wiki
        self.depth = 0
        self.skip = []
        self.games = set()
        self.titles = []
        self.pre = False
        self.parts = []
        self.lines = []
        self.prose = []
        self.in_heading = False
        self.link_type = None
        self.has_content = False

    def flush(self):
        text = "".join(self.parts)
        self.parts.clear()
        if self.pre:
            text = text.replace("\r\n", "\n")
        else:
            text = re.sub(r"[ \r\n]+", " ", text).strip()
        # Drop standalone Wiki labels on fallback, keeping links in sentences and code.
        if text and (self.pre or self.has_content):
            self.lines.append(text)
        self.has_content = False

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.append(tag)
            return
        a = dict(attrs)
        if (tag in ("script", "style", "noscript", "iframe")
                or (tag == "div" and a.get("id") == "toc")
                or (tag == "span" and "mw-editsection" in (a.get("class") or "").split())):
            self.skip.append(tag)
            return
        href = a.get("href") or ""
        if not self.wiki:
            if tag == "a" and (link := RANK_LINK.fullmatch(href)):
                self.games.add(link[1])
            # Botzone embeds the game description in a div between the actions and contests.
            if tag == "div" and (self.depth or re.search(r"min-height\s*:\s*400px\b", a.get("style") or "")):
                self.depth += 1
            if not self.depth:
                return
            if tag == "a":
                self.link_type = "other"
            if tag in self.headings:
                self.in_heading = True
            if tag == "a" and re.match(r"^(?:https?:)?//wiki\.botzone\.org\.cn/index\.php\?", href):
                self.link_type = "wiki"
                titles = parse_qs(urlsplit(href).query, keep_blank_values=True).get("title", [])
                if len(titles) == 1 and titles[0].strip() and titles[0] not in self.titles:
                    self.titles.append(titles[0])
        if tag == "pre":
            self.flush()
            self.pre = True
        elif tag == "br" and self.pre:
            self.parts.append("\n")
        elif not self.pre and (tag == "br" or tag in self.paragraphs):
            self.flush()
        elif tag in ("th", "td"):
            self.parts.append("\t")

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        if not self.wiki and not self.depth:
            return
        if tag == "a":
            self.link_type = None
        if tag in self.headings:
            self.in_heading = False
        if tag == "pre":
            self.flush()
            self.pre = False
        elif not self.pre and tag in self.paragraphs:
            self.flush()
        if tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if (self.depth or self.wiki) and not self.skip:
            self.parts.append(data)
            if self.link_type != "wiki" and data.strip():
                self.has_content = True
            if not self.wiki and not self.link_type and not self.in_heading:
                self.prose.extend(data.splitlines())

    def read(self, html):
        self.feed(html)
        self.close()
        if self.depth or self.skip or self.pre:
            raise ValueError("Game information is incomplete. Check the original page.")
        self.flush()
        return "\n".join(self.lines)


def wiki_names(game):
    """Accept complete game names and known language subpages, never a partial match."""
    names = [game["game"], game["label"]]
    return [name.casefold() + suffix for suffix in ("", "/zh-cn", "/zh-hans", "/zh", "/zh-tw", "/zh-hant", "/en")
            for name in names if name]


def has_inline_rules(article, game):
    """Exclude the standard title, play modes and Wiki pointers on link-only pages."""
    names = {key(game["game"]), key(game["label"])}
    pointer = re.compile(
        r"(?:游戏)?(?:规则|说明|资料|样例)?(?:请)?(?:前往|参见|另见|详见|参考|查看|点击|见|访问)"
        r"(?:Botzone|维基|Wiki|页面|规则|查看|链接|这里|下方|词条|详情|说明|资料)*", re.I)
    for line in article.prose:
        text = re.sub(r"\s+", "", line).strip("：:。.,，")
        if not text or key(text) in names or pointer.fullmatch(text):
            continue
        if re.fullmatch(r"Botzone.*游戏|提示[：:]该游戏支持.*对战|(?:游戏)?规则(?:与样例程序)?", text):
            continue
        return True
    return False


def details(game, rules=False):
    path = "/game/" + quote(game["game"], safe="")
    article = Article()
    inline = article.read(page(path))
    if article.games != {game["game_id"]}:
        raise ValueError("The game details do not match the catalog. Check the game.")
    result = dict(game, source=SITE + path, wiki=None)
    names = wiki_names(game)
    links = {t.casefold(): t for t in article.titles}
    title = next((links[n] for n in names if n in links), None)
    if title:
        try:
            doc = json.loads(wiki_page(title, metadata_only=not rules))["parse"]
            final = doc["title"]
            if not isinstance(final, str) or final.casefold() not in names:
                raise ValueError("The wiki entry does not match the game.")
            if rules:
                body = Article(wiki=True).read(doc["text"]["*"])
                if not body.strip():
                    raise ValueError("The wiki article is empty.")
        except RateLimited:
            raise
        except (ValueError, KeyError, TypeError):
            result["warning"] = "Could not verify the wiki entry. Refer to the game details page."
        else:
            result["wiki"] = WIKI + "/index.php?" + urlencode({"title": final})
            if rules:
                return dict(result, source=result["wiki"], text=body)
    if not rules:
        return result
    if "ENOENT" in inline or not has_inline_rules(article, game):
        reason = "Could not verify the wiki entry or rules" if title else "No verifiable rules are available for this game"
        raise ValueError(f"{reason}. See {SITE + path}")
    return dict(result, text=inline)


def judge(game):
    path = "/game/viewsrc/?" + urlencode({"game": game["game_id"], "typ": "judge"})
    client = Session()
    client.identity()
    raw, _ = client.fetch(path)
    try:
        doc = json.loads(raw)
    except ValueError:
        raise ValueError("Could not read the judge source response.") from None
    if not isinstance(doc, dict) or doc.get("success") is not True:
        raise ValueError("Judge source unavailable. Check your login, game and access permissions.")
    code = doc.get("message")
    if doc.get("binary") or not isinstance(code, str) or not code.strip():
        raise ValueError("No text version of the judge source is available.")
    return dict(game, source=SITE + path, code=code)
