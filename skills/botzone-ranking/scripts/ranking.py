"""Query a public Botzone ranking range."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import object_id, positive, run
from _botzone.leaderboard import query, status


def main():
    parser = argparse.ArgumentParser(description="查当前排名、积分、天梯状态或指定名次区间。")
    parser.add_argument("game", nargs="?", help="游戏中文名、英文名或 ID")
    parser.add_argument("--bot-id", type=object_id, help="查该 Bot 分数、名次和天梯状态。ranked_version 为在榜版本号，ranked_version_id 为复制 ID")
    parser.add_argument("--list", action="store_true", help="列出全部游戏")
    parser.add_argument("--top", type=positive, help="返回数量")
    parser.add_argument("--start", type=positive, help="起始名次（含）")
    args = parser.parse_args()
    if sum(map(bool, (args.game, args.list, args.bot_id))) != 1:
        parser.error("请在游戏、--list、--bot-id 中选一项")
    if not args.game and (args.top or args.start):
        parser.error("请在按游戏查询时指定排名范围")
    if args.bot_id:
        return status(args.bot_id)
    return query(args.game, args.top or 10, args.start or 1)


if __name__ == "__main__":
    sys.exit(run(main))
