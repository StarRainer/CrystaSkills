"""Read public standings and manage authenticated Botzone ladder participation."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import challenge, ladder_control, leaderboard, manual, object_id, positive, run
from _botzone.session import AuthRequired, Session


def arguments():
    parser = argparse.ArgumentParser(description="公开查榜、本人天梯对局与参赛管理。挑战和切换默认只预览。",
                                     allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    board = commands.add_parser("board", usage="%(prog)s GAME [START END]", help="查公开排行榜，默认前 10 名",
                                description="不指定区间时返回前 10 名。例：board Amazons 26 40 查第 26 至 40 名。")
    board.add_argument("game", help="游戏中文名、英文名或 ID")
    board.add_argument("start", type=positive, nargs="?", help="起始名次，从 1 开始")
    board.add_argument("end", type=positive, nargs="?", help="截止名次，包含该名次")
    current = commands.add_parser("status", help="查排名、积分、参赛状态和在榜版本")
    current.add_argument("bot_id", type=object_id, help="Bot ID")
    lookup = commands.add_parser("opponents", allow_abbrev=False, help="查本人可挑战名单与额度，不开局")
    manual.arguments(lookup)
    challenge_parser = challenge.arguments(commands)
    ladder_control.arguments(commands)
    args = parser.parse_args()

    if args.action == "board" and args.start is not None and (args.end is None or args.end < args.start):
        board.error("请同时填写起始和截止名次，截止名次不能小于起始名次")
    if args.action == "opponents":
        if args.bot_id and args.game is not None:
            lookup.error("请只指定本人 Bot ID 或 --game 游戏名")
        manual.parse_choice(lookup, args)
    if args.action == "challenge":
        if args.reconcile and (args.apply or args.dry_run):
            challenge_parser.error("--reconcile 不可与 --apply 或 --dry-run 同时使用")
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
                raise ValueError("Windows 应用目录已重定向，当前看不到本机会话，请在固定用户环境中核对登录。") from None
            raise
        return manual.select(manual.roster(client, manual.target(client, args)), args)
    if args.action == "challenge":
        return challenge.execute(args)
    return ladder_control.execute(args)


if __name__ == "__main__":
    sys.exit(run(main))
