"""Shared read-only HTTP and output handling for the Botzone skills."""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

SITE = "https://www.botzone.org.cn"
ID = r"[0-9a-f]{24}"
_last = 0.0


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def object_id(value):
    if not re.fullmatch(ID, value):
        raise argparse.ArgumentTypeError("请用完整的 24 位小写十六进制 ID")
    return value


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("请输入正整数")
    return n


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class RateLimited(ValueError):
    """Stop a multi-request operation on a platform rate limit."""


class RankingPage(Exception):
    """A validated public ranklist locator. The original URL is never followed."""


def get(path, private=False, *, timeout=20):
    """GET from one origin. Never forward a session to a redirect or public page."""
    global _last
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise ValueError("无效的站内路径")
    headers = {"Accept-Language": "zh-CN"}
    if private:
        if not (path == "/mybots" or path.startswith("/mybots/")):
            raise ValueError("该路径不需要身份信息")
        cookie = os.environ.get("BOTZONE_COOKIE", "").strip()
        if not cookie or not cookie.isascii() or not cookie.isprintable():
            raise ValueError("需要已配置的 BOTZONE_COOKIE，或使用登录的浏览器查看我的 Bot。")
        headers["Cookie"] = cookie
    time.sleep(max(0, .5 - (time.monotonic() - _last)))
    _last = time.monotonic()
    try:
        request = Request(SITE + path, headers=headers)
        with build_opener(NoRedirect).open(request, timeout=timeout) as response:
            limit = 12 * 1024 * 1024
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("页面超出读取上限")
            return raw, response.headers
    except HTTPError as exc:
        if exc.code == 429:
            after = exc.headers.get("Retry-After", "")
            exc.close()
            wait = f"请至少等待 {after} 秒" if re.fullmatch("[0-9]{1,8}", after) else "请稍后再试"
            raise RateLimited("平台已限流（HTTP 429），已暂停。" + wait) from None
        target = re.fullmatch(rf"(/game/ranklist/{ID})/({ID})", path)
        if not private and target and exc.code == 302:
            location = exc.headers.get("Location", "").removeprefix(SITE)
            matched = re.fullmatch(re.escape(target[1]) + r"(?:\?page=([0-9]{1,7}))?#" + target[2], location)
            if matched:
                exc.close()
                raise RankingPage(int(matched[1] or 0)) from None
        exc.close()
        raise ValueError(f"HTTP {exc.code}，请检查登录状态、资源权限或稍后再试") from None
    except (URLError, HTTPException, OSError):
        raise ValueError("无法连接 Botzone 或请求超时") from None


def page(path, private=False, *, timeout=20):
    return get(path, private, timeout=timeout)[0].decode("utf-8-sig")


def run(entry):
    try:
        result = entry()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        print(f"Botzone 操作失败：{exc}", file=sys.stderr)
        return 1
    return 0
