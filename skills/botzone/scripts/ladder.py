"""Read public standings and manage authenticated Botzone ladder participation."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import challenge, ladder_control, leaderboard, manual, object_id, positive, run
from _botzone.session import AuthRequired, Session


def arguments():
    parser = argparse.ArgumentParser(description="View public rankings, manage ladder participation and check "
                                                 "your ladder history. Challenges and status changes default to a "
                                                 "preview.",
                                     allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    board = commands.add_parser("board", usage="%(prog)s GAME [START END]",
                                help="Show public rankings (default is the top 10)",
                                description="Show the top 10 by default. Use board Amazons 26 40 to view ranks 26 "
                                            "through 40.")
    board.add_argument("game", help="Chinese or English game name or ID")
    board.add_argument("start", type=positive, nargs="?", help="First rank (starts at 1)")
    board.add_argument("end", type=positive, nargs="?", help="Last rank (inclusive)")
    current = commands.add_parser("status", help="Check rank, score, ladder status and ranked version")
    current.add_argument("bot_id", type=object_id, help="Bot ID")
    lookup = commands.add_parser("opponents", allow_abbrev=False,
                                 help="List eligible opponents and remaining quota without starting a match")
    manual.arguments(lookup)
    challenge_parser = challenge.arguments(commands)
    ladder_control.arguments(commands)
    args = parser.parse_args()

    if args.action == "board" and args.start is not None and (args.end is None or args.end < args.start):
        board.error("Specify both ranks. The last rank must be at least the first.")
    if args.action == "opponents":
        if args.bot_id and args.game is not None:
            lookup.error("Specify either your Bot ID or --game GAME.")
        manual.parse_choice(lookup, args)
    if args.action == "challenge":
        if args.reconcile and args.apply:
            challenge_parser.error("Do not combine --reconcile with --apply.")
        manual.parse_choice(challenge_parser, args)
        challenge.validate(args)
    return args


def main():
    args = arguments()
    if args.action == "board":
        if args.start is None:
            return leaderboard.board(args.game)
        return leaderboard.board(args.game, args.start, args.end)
    if args.action == "status":
        return leaderboard.status(args.bot_id)
    if args.action == "opponents":
        try:
            client = Session()
        except AuthRequired:
            if manual.temporary_profile():
                raise ValueError("Windows redirected the application data directory. "
                                 "The local session is unavailable. Check your login in a persistent user "
                                 "profile.") from None
            raise
        return manual.select(manual.roster(client, manual.target(client, args)), args)
    if args.action == "challenge":
        return challenge.execute(args)
    return ladder_control.execute(args)


if __name__ == "__main__":
    sys.exit(run(main))
