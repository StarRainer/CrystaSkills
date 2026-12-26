"""Read public match lists and replay logs without running page scripts."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import ladder, object_id, page, positive, run
from _botzone.matchlist import recent, result_for as result_for
from _botzone.replay import analyze
from _botzone.report import report


def main():
    parser = argparse.ArgumentParser(description="查已结束的对局、回放和胜负统计，不创建新对局。")
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="查询公开对局")
    listing.add_argument("--game")
    listing.add_argument("--bot", help="Bot ID 或完整名称")
    listing.add_argument("--version", type=int, help="与 --bot 合用，填从 0 开始的数字版本号")
    listing.add_argument("--before", type=object_id, help="从该对局向过去翻页")
    listing.add_argument("--limit", type=positive, default=10)
    listing.add_argument("--pages", type=positive, default=1, help="最多扫描的页数")
    replay = sub.add_parser("replay", help="解析一场对局")
    replay.add_argument("match_id", type=object_id)
    replay.add_argument("--turns", action="store_true", help="逐手查判定与耗时，按席位统计行动次数")
    replay.add_argument("--debug", action="store_true", help="包含各回合公开调试信息")
    batch = sub.add_parser("report", help="核验双人终局或离线汇总旧天梯记录")
    source = batch.add_mutually_exclusive_group(required=True)
    source.add_argument("--ladder", type=Path, help="离线读取旧天梯监控目录中的 ladder.jsonl")
    source.add_argument("--series", type=Path, help="本地 AI 对战目录")
    source.add_argument("--ids", nargs="+", type=object_id, help="已核实游戏和版本的对局 ID 列表")
    batch.add_argument("--ranked-id", type=object_id, action="append", default=[],
                       help="旧天梯记录中已核实的计分对局 ID，可重复")
    batch.add_argument("--unranked-id", type=object_id, action="append", default=[],
                       help="旧天梯记录中已核实的非计分对局 ID，可重复")
    batch.add_argument("--player", help="回放中的完整显示名，--ids 必填")
    batch.add_argument("--game", help="使用 --ids 时只作游戏与席位标注，不筛选或核实游戏")
    batch.add_argument("--cache", type=Path, help="已保存的回放摘要所在目录")
    batch.add_argument("--offline", action="store_true", help="仅使用离线摘要")
    batch.add_argument("--out", type=Path, help="输出战报到新目录")
    args = parser.parse_args()
    if args.action == "report":
        if args.ladder is not None:
            if any(x is not None for x in (args.player, args.game, args.cache, args.out)):
                batch.error("--ladder 只读取已有记录，不接受 --player、--game、--cache 或 --out")
            return ladder.report(args.ladder, args.ranked_id, args.unranked_id)
        if args.ranked_id or args.unranked_id:
            batch.error("--ranked-id 和 --unranked-id 只适用于 --ladder")
        return report(args)
    if args.action == "replay":
        return analyze(page("/match/" + args.match_id), args.match_id, args.turns, args.debug)
    if args.version is not None and (not args.bot or args.version < 0):
        parser.error("--version 需要 --bot 和非负版本号")
    return recent(args, page)


if __name__ == "__main__":
    sys.exit(run(main))
