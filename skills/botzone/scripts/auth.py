"""Sign in at a local terminal and check which account a session belongs to."""

import argparse
import getpass
import os
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import run, session
from _botzone.session import AuthRequired, Session, login


class AuthParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may otherwise echo misplaced credentials in diagnostics.
        super().error("请核对命令（见 --help）。密码只能在终端提示时输入。")


def arguments():
    cli = AuthParser(description="Botzone 本机会话。登录仅在交互终端读取，密码不落盘。")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("login", help="在本机登录并保存已核实的会话")
    sub.add_parser("status", help="检查本机是否有会话，不联网")
    sub.add_parser("whoami", help="在线验证身份")
    sub.add_parser("logout", help="移除本机保存的会话，不影响其他客户端")
    return cli.parse_args()


def main():
    action = arguments().action
    external = "BOTZONE_COOKIE" in os.environ
    if action == "logout":
        session.location().unlink(missing_ok=True)
    if action in ("status", "logout"):
        return {"saved": session.location().is_file(), "external": external, "authenticated": None}
    if action == "login":
        if external:
            raise ValueError("BOTZONE_COOKIE 优先于保存的会话，先在当前终端取消该环境变量。")
        if not session.interactive():
            raise ValueError("请在本人终端交互登录。")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                email = input("Botzone email: ").strip()
                password = getpass.getpass("Botzone password: ")
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            raise ValueError("已取消登录。") from None
        if not email or not password:
            raise AuthRequired()
        return login(email, password)
    return Session().identity()


if __name__ == "__main__":
    sys.exit(run(main))
