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
        raise ValueError("Invalid LocalAI account ID.")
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
        raise ValueError("Check the LocalAI key format.")
    return secret


def prompt(account, *, save=False):
    if not session.interactive():
        raise ValueError("Enter the LocalAI key in an interactive terminal on this machine.")
    action = "use once without saving"
    if save:
        action = ("save with DPAPI encryption" if os.name == "nt"
                  else "save unencrypted on this machine with owner-only permissions (0600), Ctrl+C to cancel")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return checked(getpass.getpass(f"LocalAI key for account {account} (input hidden, {action}) "))
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise ValueError("LocalAI key entry canceled.") from None


def configure(account, *, clear=False):
    session.require_persistent_profile()
    if not CAN_SAVE:
        raise ValueError("Local storage is unavailable. Use BOTZONE_LOCALAI_KEY or enter the key in the match "
                         "terminal for one use.")
    if account is None:
        target = _target()
        try:
            account = _confirmed(session.Session().identity()["account_id"], target)
        except session.AuthRequired:
            command = "localai.py key clear" if clear else "localai.py key"
            raise ValueError(f"Specify an account with {command} ACCOUNT_ID or sign in with auth.py login first.") from None
    path = path_for(account)
    if path.is_symlink():
        raise ValueError("Cannot safely access the LocalAI credentials file.")
    if clear:
        path.unlink(missing_ok=True)
    else:
        if ENV_KEY in os.environ:
            raise ValueError("BOTZONE_LOCALAI_KEY takes precedence. Unset it in this terminal before saving.")
        secret = prompt(account, save=True)
        # Include the account inside the protected payload to reject renamed files.
        try:
            session.save_protected(path, f"{account}\n{secret}".encode("utf8"))
        except (OSError, ValueError):
            raise ValueError("Could not safely save the LocalAI key on this machine.") from None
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
        raise ValueError("Could not parse the LocalAI settings on Botzone.") from None
    if not parser.links or parser.links == [""]:
        raise ValueError("No LocalAI connection URL found. Check that LocalAI is enabled in My Bots on Botzone.")
    if len(parser.links) != 1:
        raise ValueError("Multiple LocalAI connection URLs found. Check your Botzone settings.")
    link = re.fullmatch(rf"(?:{re.escape(SITE)})?/api/{account}/([^/?#\s\\]+)/localai/?", parser.links[0])
    if not link or re.search(r"%(?![0-9a-fA-F]{2})", link[1]):
        raise ValueError("The LocalAI URL does not match the expected site, account or format.")
    try:
        return checked(unquote(link[1], errors="strict"))
    except ValueError:
        raise ValueError("Invalid LocalAI key format on the management page. Check the LocalAI settings.") from None


def _target():
    account = os.getenv("BOTZONE_USER_ID")
    if account is not None and not re.fullmatch(ID, account):
        raise ValueError("Check BOTZONE_USER_ID.")
    return account


def _confirmed(login_account, target):
    if target is not None and login_account != target:
        raise ValueError(f"The signed-in account {login_account} differs from BOTZONE_USER_ID ({target}). "
                         "Stopped. Verify the intended account and this terminal's settings.")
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
        if ENV_KEY not in os.environ:
            session.require_persistent_profile()
        account = target
    else:
        session.require_persistent_profile()
        config = status()
        if config["external"] or len(config["saved_accounts"]) != 1:
            raise ValueError("Cannot determine the match account. Run auth.py login or set BOTZONE_USER_ID.")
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
            raise ValueError("BOTZONE_USER_ID does not match the player account. Check the environment.")
        return checked(os.environ.pop(ENV_KEY))
    if source == "saved":
        try:
            payload = session.read_secret(path).decode("utf8")
            owner, secret = payload.split("\n", 1)
            if owner != account:
                raise ValueError
            return checked(secret)
        except (OSError, ValueError):
            raise ValueError("Invalid saved LocalAI credentials. Check the file and run localai.py key "
                             f"{account}.") from None
    if source == "online":
        return _online_key(account, html)
    if session.interactive():
        return prompt(account)
    setup = f"run localai.py key {account} or " if CAN_SAVE else ""
    raise ValueError(f"LOCALAI_KEY_REQUIRED: Run auth.py login or {setup}set BOTZONE_LOCALAI_KEY. "
                     "Never send keys in chat.")
