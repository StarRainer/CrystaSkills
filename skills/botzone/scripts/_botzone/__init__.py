"""Shared read-only HTTP and output handling for the Botzone skills."""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .transport import PUBLIC_TIMEOUT, exchange
from .transport import RateLimited as RateLimited

if sys.version_info < (3, 12):
    raise SystemExit("Botzone requires Python 3.12 or later.")

SITE = "https://www.botzone.org.cn"
WIKI = "https://wiki.botzone.org.cn"
ID = r"[0-9a-f]{24}"
_last = 0.0


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def object_id(value):
    if not re.fullmatch(ID, value):
        raise argparse.ArgumentTypeError("Enter the full ID (24 lowercase hexadecimal characters).")
    return value


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("Enter a positive integer.")
    return n


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class RankingPage(Exception):
    """A validated public ranklist locator. The original URL is never followed."""


def get(path, private=False, *, timeout=PUBLIC_TIMEOUT):
    """GET from one origin. Never forward a session to a redirect or public page."""
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise ValueError("Invalid site path.")
    headers = {"Accept-Language": "zh-CN"}
    if private:
        if not (path == "/mybots" or path.startswith("/mybots/")):
            raise ValueError("This endpoint does not require credentials.")
        from .session import credentials
        headers["Cookie"] = credentials()
    return _read(SITE, path, headers, timeout)


def wiki_page(title, *, metadata_only=False):
    """Resolve Wiki redirects on the fixed host without sending credentials."""
    prop = "displaytitle" if metadata_only else "text"
    query = urlencode(dict(action="parse", format="json", prop=prop, redirects=1, page=title))
    raw, _ = _read(WIKI, "/api.php?" + query, {"Accept-Language": "zh-CN"}, PUBLIC_TIMEOUT)
    return raw


def _read(origin, path, headers, timeout):
    global _last
    time.sleep(max(0, .5 - (time.monotonic() - _last)))
    _last = time.monotonic()
    def redirect(location):
        target = re.fullmatch(rf"(/game/ranklist/{ID})/({ID})", path)
        if "Cookie" not in headers and target:
            matched = re.fullmatch(re.escape(target[1]) + r"(?:\?page=([0-9]{1,7}))?#" + target[2],
                                   location.removeprefix(SITE))
            if matched:
                raise RankingPage(int(matched[1] or 0))

    return exchange(build_opener(NoRedirect), Request(origin + path, headers=headers),
                    timeout=timeout, limit=12 * 1024**2, private="Cookie" in headers, redirect=redirect)


def page(path, private=False, *, timeout=PUBLIC_TIMEOUT):
    return get(path, private, timeout=timeout)[0].decode("utf-8-sig")


def run(entry, *, failed=None):
    try:
        result = entry()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        from .errors import report
        report(exc)
        return 1
    return int(bool(failed and failed(result)))
