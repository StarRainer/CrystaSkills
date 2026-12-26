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
    parser = MatchParser(description="查询公开对局、读取完整回放或下载 JSON。无需登录。", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser(
        "list", help="查询最近的公开对局", allow_abbrev=False,
        usage="%(prog)s [--before MATCH_ID]\n"
              "       %(prog)s game GAME [COUNT] [--before MATCH_ID]\n"
              "       %(prog)s bot BOT_ID [COUNT] [--version N] [--before MATCH_ID]",
        description="默认取最近 10 局，自动向过去翻页。每局 source 是回放链接，status=finished 表示已完成，"
                    "raw_status 保留平台原文。")
    listing.add_argument("scope", choices=("game", "bot"), nargs="?", help="按游戏或 Bot 查，省略时查全平台")
    listing.add_argument("target", nargs="?", metavar="TARGET", help="游戏中文名、英文名、游戏 ID 或 Bot ID")
    listing.add_argument("count", type=positive, nargs="?", default=10, metavar="COUNT", help="希望返回的局数")
    listing.add_argument("--version", type=int, action=Once, metavar="N", help="仅限 bot，填从 0 开始的版本号")
    listing.add_argument("--before", type=object_id, action=Once, metavar="MATCH_ID", help="从上次的 next_before 继续")
    detail = commands.add_parser("detail", help="查看单局公开信息和完整交互日志", allow_abbrev=False,
                                 description="source 是回放链接。已结束的回放返回 status=finished，"
                                             "raw_status 为公开列表状态原文，无法取得时为空。")
    detail.add_argument("match_id", type=object_id, metavar="MATCH_ID")
    download = commands.add_parser(
        "download", help="下载对局 JSON，已有文件校验通过后跳过", allow_abbrev=False,
        description="不覆盖已有文件。本地结构校验失败计入 failed。退出码 0 表示全部下载或正常跳过，"
                    "1 表示有失败或未尝试，2 表示参数错误。非零时也请读取标准输出的 JSON。")
    download.add_argument("directory", type=Path, metavar="DIR", help="本地目录，缺失时创建")
    download.add_argument("ids", nargs="+", type=object_id, metavar="MATCH_ID", help="一个或多个对局 ID")
    return parser, listing


def arguments(parsers_for_command=None):
    parser, listing = parsers_for_command or parsers()
    args = parser.parse_args()
    if args.action != "list":
        return args
    if args.scope and not args.target:
        listing.error("请指定游戏名称、游戏 ID 或 Bot ID")
    if args.version is not None and (args.scope != "bot" or args.version < 0):
        listing.error("--version 只适用于 list bot，版本号从 0 开始")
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
            listing.error("Bot 没有这个版本")
    # Bot filtering happens locally. Bound sparse scans and expose a resumable cursor.
    pages = max(50, (args.count + 19) // 20) if bot else None
    return matchlist.recent(args.count, page, game=game, bot=bot, version=args.version, before=args.before,
                            pages=pages)


if __name__ == "__main__":
    sys.exit(run(main, failed=lambda data: data.get("failed") or data.get("pending_ids")))
