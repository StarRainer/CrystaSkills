"""Look up games, rules, examples and judge source on Botzone."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import SITE, catalog, game_info, run


def arguments():
    parser = argparse.ArgumentParser(description="查询 Botzone 游戏资料。仅查看裁判代码需要登录。")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="列出所有游戏的中英文名、ID 和玩家人数")
    for name, help_text in (("info", "查询人数、详情和规则链接"),
                            ("rules", "读取官方规则、交互说明和页面内的示例"),
                            ("judge", "登录后查看平台允许访问的裁判源码")):
        sub.add_parser(name, help=help_text).add_argument("game", help="中文名、英文名或游戏 ID")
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
