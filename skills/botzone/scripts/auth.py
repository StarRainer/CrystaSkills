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
        super().error("Check --help for usage. Enter passwords only at the terminal prompt.")


def arguments():
    cli = AuthParser(description="Manage the Botzone session on this machine. Login is interactive. "
                                 "Passwords are never saved.")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("login", help="Sign in and save the verified session")
    sub.add_parser("status", help="Check local session settings and profile redirection offline")
    sub.add_parser("whoami", help="Verify the signed-in account online")
    sub.add_parser("logout", help="Remove the local session without affecting other clients")
    return cli.parse_args()


def main():
    action = arguments().action
    external = "BOTZONE_COOKIE" in os.environ
    if action == "status":
        return dict(saved=session.location().is_file(), external=external, authenticated=None,
                    profile_redirected=session.profile_redirected())
    if action == "whoami":
        return Session().identity()

    session.require_persistent_profile()
    if action == "logout":
        session.location().unlink(missing_ok=True)
        return dict(saved=session.location().is_file(), external=external, authenticated=None)
    if action == "login":
        if external:
            raise ValueError("BOTZONE_COOKIE takes precedence. Unset it in this terminal before signing in.")
        if not session.interactive():
            raise ValueError("Sign in from your own interactive terminal.")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                email = input("Botzone email: ").strip()
                password = getpass.getpass("Botzone password: ")
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            raise ValueError("Login canceled.") from None
        if not email or not password:
            raise AuthRequired()
        return login(email, password)


if __name__ == "__main__":
    sys.exit(run(main))
