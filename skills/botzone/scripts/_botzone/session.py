"""Account-scoped HTTPS transport, separate from public queries."""

import ctypes
import json
import os
import re
import sys
import tempfile
import time
from http.client import HTTPException
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from . import SITE, NoRedirect, RateLimited
from .errors import Problem


class AuthRequired(ValueError):
    def __init__(self):
        super().__init__("AUTH_REQUIRED: 请在可信终端运行 auth.py login，或配置本机会话。")


class Uncertain(Problem):
    """A write may have reached the service. Read back before any retry."""

    def __init__(self, message="", *, error_code="WRITE_UNKNOWN", phase="submit", **details):
        details.setdefault("status", "pending")
        super().__init__(message, error_code=error_code, phase=phase, **details)


def interactive():
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    # Windows also reports the NUL device as a TTY. Require a real console.
    import msvcrt
    try:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        mode = ctypes.c_ulong()
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (OSError, ValueError):
        return False


def location():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "CrystaSkills" / "botzone.dpapi"
    return Path.home() / ".local" / "state" / "crystaskills" / "botzone.session"


def protect(data, decrypt=False):
    """Use current-user DPAPI on Windows and file permissions elsewhere."""
    if os.name != "nt":
        return data

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    result = Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError("本机无法处理会话，请重新登录。")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def check_cookie(raw):
    if not raw or not raw.isascii() or not raw.isprintable() or "=" not in raw or len(raw) > 16384:
        raise AuthRequired()
    return raw


def save(cookie):
    save_protected(location(), check_cookie(cookie).encode("ascii"))


def save_protected(path, data):
    payload = protect(data)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def credentials():
    if "BOTZONE_COOKIE" in os.environ:
        return check_cookie(os.environ["BOTZONE_COOKIE"].strip())
    path = location()
    try:
        if path.is_symlink() or (os.name != "nt" and path.stat().st_mode & 0o077):
            raise AuthRequired()
        return check_cookie(protect(path.read_bytes(), decrypt=True).decode("ascii"))
    except (FileNotFoundError, UnicodeError):
        raise AuthRequired() from None


def request(path, *, cookie=None, data=None, content_type=None, jar=None, limit=12 * 1024**2):
    """Never redirect private traffic or include response bodies in errors."""
    if (not path.startswith("/") or path.startswith("//") or "\\" in path
            or "#" in path or any(ord(c) < 32 for c in path)):
        raise ValueError("无效的 Botzone 请求路径")
    headers = {"Accept-Language": "zh-CN"}
    if cookie:
        headers["Cookie"] = check_cookie(cookie)
    if data is not None:
        headers["Content-Type"] = content_type or "application/x-www-form-urlencoded"
        headers["Origin"] = SITE
        headers["Referer"] = SITE + "/"
        headers["X-Requested-With"] = "XMLHttpRequest"
    handlers = [NoRedirect]
    if jar is not None:
        handlers.append(HTTPCookieProcessor(jar))
    try:
        req = Request(SITE + path, data=data, headers=headers)
        with build_opener(*handlers).open(req, timeout=30) as response:
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise Uncertain("响应过大，请核对远端状态。")
            return raw, response.headers
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403) or (300 <= exc.code < 400 and data is None):
            raise AuthRequired() from None
        if exc.code == 429:
            raise RateLimited("Botzone 限流，暂停请求。") from None
        if data is not None:
            raise Uncertain(f"HTTP {exc.code}，写入结果待核对。") from None
        raise ValueError(f"Botzone HTTP {exc.code}") from None
    except (OSError, HTTPException):
        if data is not None:
            raise Uncertain("网络异常，写入结果待核对。") from None
        raise ValueError("Botzone 连接失败。") from None


def login(email, password):
    jar = CookieJar()
    raw, _ = request("/login", data=urlencode({"email": email, "password": password}).encode(), jar=jar)
    try:
        result = json.loads(raw)
    except (UnicodeError, ValueError):
        raise AuthRequired() from None
    if not isinstance(result, dict) or result.get("success") not in (True, 1):
        raise AuthRequired()
    probe = Request(SITE + "/mybots")
    jar.add_cookie_header(probe)
    cookie = check_cookie(probe.get_header("Cookie"))
    identity = Session(cookie).identity()
    save(cookie)
    return identity


class Session:
    def __init__(self, cookie=None):
        self._cookie = credentials() if cookie is None else check_cookie(cookie)
        self._last = 0.0

    def fetch(self, path, **kwargs):
        time.sleep(max(0, .5 - (time.monotonic() - self._last)))
        self._last = time.monotonic()
        return request(path, cookie=self._cookie, **kwargs)

    def html(self, path):
        raw, _ = self.fetch(path)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            raise ValueError("无法解析 Botzone 页面。") from None
        if re.search(r"""id=["']frmLogin["']""", text) and "botlistitem" not in text:
            raise AuthRequired()
        return text

    def identity(self, html=None):
        if html is None:
            html = self.html("/mybots")
        if not re.search(r"""id=["']games["']|botlistitem""", html):
            raise AuthRequired()
        ids = set(re.findall(r"""href=["']/user/([a-f0-9]{24})["']""", html))
        if len(ids) != 1:
            raise ValueError("无法确定账号 ID，请核对个人 Bot 列表。")
        return {"authenticated": True, "account_id": ids.pop()}

    def require(self, expected):
        html = self.html("/mybots")
        if self.identity(html)["account_id"] != expected:
            raise ValueError("登录账号与目标不符。")
        return html
