"""Query and download public Botzone match data without a session."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import matchdata, matchlist, object_id, page, positive, run
from _botzone.bots import details
from _botzone.catalog import select_game
from _botzone.writes import Once


class MatchParser(argparse.ArgumentParser):
    def error(self, message):
        # No batch has started, so no per-match results exist.
        print(json.dumps({"error": message}, ensure_ascii=False))
        super().error(message)


def parsers():
    parser = MatchParser(description="Find public matches, read complete replays or download JSON. No login required.",
                         allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser(
        "list", help="Find recent public matches", allow_abbrev=False,
        usage="%(prog)s [--before MATCH_ID]\n"
              "       %(prog)s game GAME [COUNT] [--before MATCH_ID]\n"
              "       %(prog)s bot BOT_ID [COUNT] [--version N] [--before MATCH_ID]",
        description="Return the 10 most recent matches by default and page back automatically. "
                    "Each source links to the replay. status=finished means the match ended. "
                    "raw_status preserves the original platform text.")
    listing.add_argument("scope", choices=("game", "bot"), nargs="?",
                         help="Filter by game or Bot. Omit to search all public matches.")
    listing.add_argument("target", nargs="?", metavar="TARGET", help="Chinese or English game name, game ID or Bot ID")
    listing.add_argument("count", type=positive, nargs="?", default=10, metavar="COUNT", help="Number of matches to return")
    listing.add_argument("--version", type=int, action=Once, metavar="N",
                         help="Zero-based version number for list bot only")
    listing.add_argument("--before", type=object_id, action=Once, metavar="MATCH_ID",
                         help="Continue from the previous next_before value")
    detail = commands.add_parser("detail",
                                 help="Show one public match and its complete interaction log", allow_abbrev=False,
                                 description="The source field links to the replay. "
                                             "Completed replays have status=finished. "
                                             "raw_status contains the original status from the public list, or "
                                             "null if unavailable.")
    detail.add_argument("match_id", type=object_id, metavar="MATCH_ID")
    download = commands.add_parser(
        "download", help="Download match JSON and skip verified local files", allow_abbrev=False,
        description="Existing files are never overwritten. Invalid local files count as failed. "
                    "Exit code 0 means all files were saved or safely skipped, "
                    "1 means some failed or were not attempted, and 2 means invalid arguments. "
                    "Check stdout for JSON even on failure.")
    download.add_argument("directory", type=Path, metavar="DIR", help="Local directory to create if missing")
    download.add_argument("ids", nargs="+", type=object_id, metavar="MATCH_ID", help="One or more match IDs")
    return parser, listing


def arguments(parsers_for_command=None):
    parser, listing = parsers_for_command or parsers()
    args = parser.parse_args()
    if args.action != "list":
        return args
    if args.scope and not args.target:
        listing.error("Specify a game name, game ID or Bot ID.")
    if args.version is not None and (args.scope != "bot" or args.version < 0):
        listing.error("Use --version only with list bot. Version numbers start at 0.")
    if args.scope == "bot":
        try:
            object_id(args.target)
        except argparse.ArgumentTypeError as exc:
            listing.error(str(exc))
    return args


def main():
    parser, listing = parsers()
    args = arguments((parser, listing))
    if args.action == "download":
        return matchdata.download(args.directory, args.ids, page)
    if args.action == "detail":
        return matchdata.detail(args.match_id, page)

    game = bot = None
    if args.scope == "game":
        game = select_game(args.target)
    elif args.scope == "bot":
        bot = args.target
        game = details(bot, private=False)
        if args.version is not None and args.version >= len(game["versions"]):
            listing.error("This Bot has no such version.")
    # Bot filtering happens locally. Bound sparse scans and expose a resumable cursor.
    pages = max(50, (args.count + 19) // 20) if bot else None
    return matchlist.recent(args.count, page, game=game, bot=bot, version=args.version, before=args.before,
                            pages=pages)


if __name__ == "__main__":
    sys.exit(run(main, failed=lambda data: data.get("failed") or data.get("pending_ids")))
