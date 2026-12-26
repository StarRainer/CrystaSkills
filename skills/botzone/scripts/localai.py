"""Run one local AI in a Botzone match, or manage its separate key."""

import argparse
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import object_id, run
from _botzone.localai.auth import check, configure, status as key_status
from _botzone.localai.play import play


class LocalAIParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse can echo a misplaced secret as an unrecognized argument.
        if sys.argv[1:2] == ["key"]:
            message = "Check key --help for usage. Enter keys only at the terminal prompt."
        super().error(message)


def key_target(value):
    return value if value in ("status", "check", "clear") else object_id(value)


def arguments():
    parser = LocalAIParser(description="Play one match with a local engine or manage its LocalAI key.")
    sub = parser.add_subparsers(dest="action", required=True)
    key = sub.add_parser("key", help="Manage LocalAI keys without starting a match",
                         usage="%(prog)s [ACCOUNT_ID]\n"
                               "       %(prog)s {status,check}\n"
                               "       %(prog)s clear [ACCOUNT_ID]",
                         description="Enter a key interactively to save it. Linux and macOS use an unencrypted "
                                     "file with mode 0600. Windows uses DPAPI. "
                                     "Use check to verify the login, match account and key source without "
                                     "starting a match. Stop on account conflicts. "
                                     "Use clear ACCOUNT_ID only when asked to remove that key.")
    key.add_argument("target", nargs="?", type=key_target, metavar="ACCOUNT_ID or action",
                     help="Account ID, status for offline settings, check for the selected account and key "
                          "source, or clear to remove a saved key")
    key.add_argument("account", nargs="?", type=object_id, metavar="ACCOUNT_ID", help="Account whose saved key to remove")
    match = sub.add_parser("play", help="Start one match with players in seat order",
                           description="Start a real match. List players in seat order starting at 0. Use me exactly once.")
    match.add_argument("game", metavar="GAME", help="Botzone game name")
    match.add_argument("engine", type=Path, metavar="ENGINE", help="Path to a trusted local executable")
    match.add_argument("protocol", choices=("simple", "json"), help="Required engine protocol")
    match.add_argument("players", type=lambda v: v if v == "me" else object_id(v), nargs="+",
                       metavar="PLAYER", help="Use me for the local engine and full Bot IDs for all other seats. "
                                              "The game determines the player count.")
    if any(a.split("=")[0] in ("--key", "--secret", "--token", "--cookie", "--localai-key") for a in sys.argv[1:]):
        parser.error("Never put keys or cookies on the command line.")
    args = parser.parse_args()
    if args.action == "key" and args.account and args.target != "clear":
        key.error("Only clear accepts a following account ID.")
    if args.action == "play" and (args.players.count("me") != 1 or len(args.players) < 2):
        match.error("List exactly one me and at least one Bot ID in seat order.")
    return args


def main():
    args = arguments()
    if args.action == "key":
        if args.target == "status":
            return key_status()
        if args.target == "check":
            return check()
        if args.target == "clear":
            return configure(args.account, clear=True)
        return configure(args.target)

    return play(args.game, args.engine, args.protocol, args.players)


if __name__ == "__main__":
    if os.name == "posix" and sys.argv[1:2] == ["play"]:
        # Route terminal closure and scheduler shutdown through asyncio's Ctrl-C cleanup.
        # Background shells can inherit SIG_IGN, which would also disable asyncio cancellation.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        for sig in (signal.SIGHUP, signal.SIGTERM):
            signal.signal(sig, lambda *_: signal.raise_signal(signal.SIGINT))
    sys.exit(run(main))
