"""Manage LocalAI keys separately from Botzone login cookies."""

import getpass
import os
import re
import warnings

from . import ID, session

CAN_SAVE = os.name == "nt"
ENV_KEY = "BOTZONE_LOCALAI_KEY"


def path_for(account):
    if not re.fullmatch(ID, account):
        raise ValueError("LocalAI 账号 ID 无效")
    return session.location().with_name(f"localai-{account}.dpapi")


def status():
    """Inspect filenames only. No key decryption, login, polling or match creation."""
    accounts = []
    if CAN_SAVE:
        for path in session.location().parent.glob("localai-*.dpapi"):
            match = re.fullmatch(rf"localai-({ID})\.dpapi", path.name)
            if match and not path.is_symlink() and path.is_file():
                accounts.append(match[1])
    external = ENV_KEY in os.environ
    owner = os.getenv("BOTZONE_USER_ID", "") if external else ""
    return dict(saved_accounts=sorted(accounts), external=external,
                external_account=owner if re.fullmatch(ID, owner) else None,
                can_save=CAN_SAVE, authenticated=None)


def checked(secret):
    if not secret or secret.isspace() or len(secret) > 10 or not secret.isprintable() or secret in (".", ".."):
        raise ValueError("请检查 LocalAI 密钥格式")
    return secret


def prompt(account, *, save=False):
    if not session.interactive():
        raise ValueError("请在本机交互终端输入 LocalAI 密钥")
    action = "加密保存" if save else "仅本次使用"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return checked(getpass.getpass(f"账号 {account} 的 LocalAI 密钥（不回显，{action}） "))
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise ValueError("已取消输入 LocalAI 密钥") from None


def configure(account, *, clear=False):
    if not CAN_SAVE:
        raise ValueError("此系统暂不支持加密保存，请用 BOTZONE_LOCALAI_KEY 或在对战终端临时输入")
    if account is None:
        try:
            account = session.Session().identity()["account_id"]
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
            raise ValueError("无法在本机加密保存 LocalAI 密钥") from None
    return dict(account_id=account, saved=not clear, external=ENV_KEY in os.environ, authenticated=None)


def credential(account):
    path = path_for(account)
    if ENV_KEY in os.environ:
        if os.getenv("BOTZONE_USER_ID", account) != account:
            raise ValueError("BOTZONE_USER_ID 与对战账号不符，请先核对环境变量")
        return checked(os.environ.pop(ENV_KEY))
    if CAN_SAVE:
        try:
            if path.is_symlink():
                raise ValueError
            payload = session.protect(path.read_bytes(), decrypt=True).decode("utf8")
            owner, secret = payload.split("\n", 1)
            if owner != account:
                raise ValueError
            return checked(secret)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            raise ValueError(f"本机 LocalAI 凭据异常，请核对后运行 localai.py key {account}") from None
    if session.interactive():
        return prompt(account)
    setup = f"运行 localai.py key {account} 或" if CAN_SAVE else ""
    raise ValueError(f"LOCALAI_KEY_REQUIRED: 请在本人终端{setup}配置 BOTZONE_LOCALAI_KEY，勿在聊天发送密钥")
