"""Look up games, rules, examples and judge source on Botzone."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import SITE, catalog, game_info, run


def arguments():
    parser = argparse.ArgumentParser(description="Look up Botzone game information. Only judge source requires login.")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="List game names in Chinese and English, IDs and player counts")
    for name, help_text in (("info", "Show player counts, game details and rule links"),
                            ("rules", "Read official rules, protocol instructions and examples"),
                            ("judge", "View accessible judge source after signing in")):
        sub.add_parser(name, help=help_text).add_argument("game", help="Chinese or English game name or game ID")
    return parser.parse_args()


def main():
    args = arguments()
    if args.action == "list":
        return dict(source=SITE + "/games", games=catalog.games(catalog.fetch("/games")))
    game = catalog.select_game(args.game)
    if args.action == "judge":
        return game_info.judge(game)
    return game_info.details(game, rules=args.action == "rules")


if __name__ == "__main__":
    sys.exit(run(main))
