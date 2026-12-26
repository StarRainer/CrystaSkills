"""Account-scoped HTTPS transport, separate from public queries."""

import ctypes
import json
import os
import re
import stat
import sys
import tempfile
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from . import SITE, NoRedirect
from .transport import ACCOUNT_TIMEOUT, exchange
from .errors import Problem


class AuthRequired(Problem):
    def __init__(self, *, phase="authenticate"):
        super().__init__("AUTH_REQUIRED: Run auth.py login in a trusted terminal or configure a local session.",
                         error_code="AUTH_REQUIRED", phase=phase, next_command=["auth.py", "login"])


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


def profile_redirected():
    """Recognize the Windows host's temporary profile marker without probing other profiles."""
    return os.name == "nt" and "#!sandbox." in os.environ.get("LOCALAPPDATA", "").lower()


def require_persistent_profile():
    if profile_redirected():
        raise Problem("Windows redirected the application data directory. Use the original persistent profile "
                      "through the host's approval flow. Verify prior operations before signing in or retrying.",
                      error_code="WINDOWS_PROFILE_REDIRECTED", phase="environment",
                      profile_redirected=True, persistent_profile_required=True)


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
        raise ValueError("Cannot access the saved session. Sign in again.")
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


def check_secret_directory(folder):
    if os.name == "posix":
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("The credentials directory must belong to you and must not be writable by other users.")


def account_directory(scope, account):
    # An external cookie cannot restore the original locks, previews or pending records.
    require_persistent_profile()
    # parents=True would create the state root with the user's default group permissions.
    root = location().parent
    for folder in (root, root / scope, root / scope / account):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        check_secret_directory(folder)
    return folder.resolve(strict=True)


def check_private(stream):
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Use a regular file that only you can access.")


def save_protected(path, data):
    payload = protect(data)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_secret_directory(path.parent)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            if os.name == "posix":
                check_private(tmp)
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def read_secret(path):
    """Validate the opened file before reading. Never block on a FIFO or follow a POSIX symlink."""
    if os.name == "posix":
        check_secret_directory(path.parent)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            check_private(stream)
            data = stream.read(65537)
    else:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Invalid local credentials file.")
        with path.open("rb") as stream:
            data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("The local credentials file is too large.")
    return protect(data, decrypt=True)


def credentials():
    if "BOTZONE_COOKIE" in os.environ:
        return check_cookie(os.environ["BOTZONE_COOKIE"].strip())
    require_persistent_profile()
    try:
        return check_cookie(read_secret(location()).decode("ascii"))
    except (OSError, ValueError):
        raise AuthRequired() from None


def request(path, *, cookie=None, data=None, content_type=None, jar=None, limit=12 * 1024**2):
    """Never redirect private traffic or include response bodies in errors."""
    if (not path.startswith("/") or path.startswith("//") or "\\" in path
            or "#" in path or any(ord(c) < 32 for c in path)):
        raise ValueError("Invalid Botzone request path.")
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
    req = Request(SITE + path, data=data, headers=headers)
    return exchange(build_opener(*handlers), req, timeout=ACCOUNT_TIMEOUT, limit=limit, private=True)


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
            raise ValueError("Could not parse the Botzone page.") from None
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
            raise ValueError("Could not determine the account ID. Check your Bot list.")
        return {"authenticated": True, "account_id": ids.pop()}

    def require(self, expected):
        html = self.html("/mybots")
        if self.identity(html)["account_id"] != expected:
            raise ValueError("The signed-in account does not match the target.")
        return html
