"""Query a public Botzone ranking range."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import positive, run
from _botzone.leaderboard import query


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", nargs="?", help="游戏中文名、英文名或 ID")
    parser.add_argument("--list", action="store_true", help="列出全部游戏")
    parser.add_argument("--top", type=positive, default=10, help="返回数量")
    parser.add_argument("--start", type=positive, default=1, help="起始名次（含）")
    args = parser.parse_args()
    if args.list == (args.game is not None):
        parser.error("请指定游戏名或 --list，二选一")
    return query(args.game, args.top, args.start)


if __name__ == "__main__":
    sys.exit(run(main))
