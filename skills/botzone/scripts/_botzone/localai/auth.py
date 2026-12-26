"""Manage LocalAI keys separately from Botzone login cookies."""

import getpass
import os
import re
import warnings
from html.parser import HTMLParser
from urllib.parse import unquote

from .. import ID, SITE, session

CAN_SAVE = os.name in ("posix", "nt")
KEY_SUFFIX = ".dpapi" if os.name == "nt" else ".key"
ENV_KEY = "BOTZONE_LOCALAI_KEY"


def path_for(account):
    if not re.fullmatch(ID, account):
        raise ValueError("LocalAI 账号 ID 无效")
    return session.location().with_name(f"localai-{account}{KEY_SUFFIX}")


def status():
    """Inspect filenames only. No key decryption, login, polling or match creation."""
    accounts = []
    folder = session.location().parent
    if CAN_SAVE and folder.exists():
        for path in folder.iterdir():
            match = re.fullmatch(rf"localai-({ID}){re.escape(KEY_SUFFIX)}", path.name)
            if match and not path.is_symlink() and path.is_file():
                accounts.append(match[1])
    return dict(saved_accounts=sorted(accounts), external=ENV_KEY in os.environ,
                external_account=_target(),
                can_save=CAN_SAVE, authenticated=None)


def checked(secret):
    if not secret or secret.isspace() or len(secret) > 10 or not secret.isprintable() or secret in (".", ".."):
        raise ValueError("请检查 LocalAI 密钥格式")
    return secret


def prompt(account, *, save=False):
    if not session.interactive():
        raise ValueError("请在本机交互终端输入 LocalAI 密钥")
    action = "仅本次使用"
    if save:
        action = "DPAPI 加密保存" if os.name == "nt" else "保存到本机未加密文件，权限 0600，仅本人读写，Ctrl+C 取消"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return checked(getpass.getpass(f"账号 {account} 的 LocalAI 密钥（不回显，{action}） "))
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise ValueError("已取消输入 LocalAI 密钥") from None


def configure(account, *, clear=False):
    if not CAN_SAVE:
        raise ValueError("此系统暂不支持本机保存，请用 BOTZONE_LOCALAI_KEY 或在对战终端临时输入")
    if account is None:
        target = _target()
        try:
            account = _confirmed(session.Session().identity()["account_id"], target)
        except session.AuthRequired:
            command = "localai.py key clear" if clear else "localai.py key"
            raise ValueError(f"请用 {command} ACCOUNT_ID 指定账号，或先用 auth.py login 登录") from None
    path = path_for(account)
    if path.is_symlink():
        raise ValueError("无法安全访问本机的 LocalAI 凭据文件")
    if clear:
        path.unlink(missing_ok=True)
    else:
        if ENV_KEY in os.environ:
            raise ValueError("BOTZONE_LOCALAI_KEY 优先，请先在当前终端取消该环境变量再保存")
        secret = prompt(account, save=True)
        # Include the account inside the protected payload to reject renamed files.
        try:
            session.save_protected(path, f"{account}\n{secret}".encode("utf8"))
        except (OSError, ValueError):
            raise ValueError("无法在本机安全保存 LocalAI 密钥") from None
    return dict(account_id=account, saved=not clear, external=ENV_KEY in os.environ, authenticated=None)


class _ConnectLink(HTMLParser):
    """Collect the official link only. Never visit or display its target."""

    def __init__(self):
        super().__init__()
        self.in_form = False
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.in_form = dict(attrs).get("id") == "frmLocalAIConfig"
        if self.in_form and tag == "a" and ("id", "aConnectURL_localai") in attrs:
            self.links.extend(value or "" for name, value in attrs if name == "href")

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


def _online_key(account, html):
    parser = _ConnectLink()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError):
        raise ValueError("无法解析 Botzone 本地 AI 设置") from None
    if not parser.links or parser.links == [""]:
        raise ValueError("未找到 LocalAI 连接地址，请在 Botzone 的「我的 Bots」核对本地 AI 是否已启用")
    if len(parser.links) != 1:
        raise ValueError("LocalAI 连接地址不唯一，请核对平台设置")
    link = re.fullmatch(rf"(?:{re.escape(SITE)})?/api/{account}/([^/?#\s\\]+)/localai/?", parser.links[0])
    if not link or re.search(r"%(?![0-9a-fA-F]{2})", link[1]):
        raise ValueError("LocalAI 地址与站点、账号或预期格式不符")
    try:
        return checked(unquote(link[1], errors="strict"))
    except ValueError:
        raise ValueError("管理页中的 LocalAI 密钥格式异常，请核对本地 AI 设置") from None


def _target():
    account = os.getenv("BOTZONE_USER_ID")
    if account is not None and not re.fullmatch(ID, account):
        raise ValueError("请核对 BOTZONE_USER_ID")
    return account


def _confirmed(login_account, target):
    if target is not None and login_account != target:
        raise ValueError(f"登录账号 {login_account} 与 BOTZONE_USER_ID 指定的 {target} 不符，"
                         "已停止。请核对目标账号和当前终端的账号设置")
    return login_account


def _has_session():
    if "BOTZONE_COOKIE" in os.environ:
        return True
    try:
        session.location().lstat()
    except FileNotFoundError:
        return False
    # An invalid session (including a broken symlink) must not select another account.
    return True


def _source(account, online):
    if ENV_KEY in os.environ:
        return "environment"
    if CAN_SAVE:
        path = path_for(account)
        if path.is_symlink() or path.exists():
            return "saved"
    return "online" if online else "prompt"


def _resolve():
    """Resolve identity before selecting a key, including for explicit overrides."""
    target = _target()
    login_account = html = None
    if _has_session():
        login = session.Session()
        html = login.html("/mybots")
        login_account = login.identity(html)["account_id"]
        account = _confirmed(login_account, target)
    elif target is not None:
        account = target
    else:
        config = status()
        if config["external"] or len(config["saved_accounts"]) != 1:
            raise ValueError("无法确定对战账号，请先用 auth.py login 登录或设置 BOTZONE_USER_ID")
        account = config["saved_accounts"][0]
    info = dict(login_account=login_account, account_id=account, key_source=_source(account, html is not None))
    return info, html


def check():
    """Check online discovery and report the source play would use without reading local secrets."""
    info, html = _resolve()
    if html is not None:
        _online_key(info["account_id"], html)
    return dict(**info, available=html is not None, authenticated=None)


def play_credentials():
    # Reuse the same verified page and selected source. Never return secrets in info.
    info, html = _resolve()
    secret = credential(info["account_id"], source=info["key_source"], html=html)
    return info, secret


def credential(account, *, source=None, html=None):
    path = path_for(account)
    source = source or _source(account, html is not None)
    if source == "environment":
        if os.getenv("BOTZONE_USER_ID", account) != account:
            raise ValueError("BOTZONE_USER_ID 与对战账号不符，请先核对环境变量")
        return checked(os.environ.pop(ENV_KEY))
    if source == "saved":
        try:
            payload = session.read_secret(path).decode("utf8")
            owner, secret = payload.split("\n", 1)
            if owner != account:
                raise ValueError
            return checked(secret)
        except (OSError, ValueError):
            raise ValueError(f"本机 LocalAI 凭据异常，请核对后运行 localai.py key {account}") from None
    if source == "online":
        return _online_key(account, html)
    if session.interactive():
        return prompt(account)
    setup = f"运行 localai.py key {account} 或" if CAN_SAVE else ""
    raise ValueError(f"LOCALAI_KEY_REQUIRED: 请用 auth.py login 登录，或{setup}配置 BOTZONE_LOCALAI_KEY，"
                     "勿在聊天发送密钥")
