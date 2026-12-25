"""Inspect and manage the ladder, plan opponents and report results."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import ladder_control, object_id, positive, run
from _botzone.ladder import plan, report, watch
from _botzone.leaderboard import status


def main():
    parser = argparse.ArgumentParser(description="选对手、跟踪积分、查询天梯对局和管理上榜状态。切换默认只预览。")
    commands = parser.add_subparsers(dest="action", required=True)
    current = commands.add_parser("status", help="单次查榜")
    monitor = commands.add_parser("watch", help="定次监控并去重核验新回放")
    select = commands.add_parser("plan", help="生成候选对手清单，不开局")
    for cmd in (current, monitor, select):
        cmd.add_argument("bot_id", type=object_id, help="Bot ID，不填版本复制 ID")
    for cmd in (monitor, select):
        cmd.add_argument("--version-id", type=object_id, help="锁定己方在榜版本的复制 ID，在榜版须与最新版一致")
        cmd.add_argument("--target", type=positive, help="达到该分数时停止选人或采样，不发起比赛")
    monitor.add_argument("--out", type=Path, required=True)
    monitor.add_argument("--resume", action="store_true")
    monitor.add_argument("--samples", type=positive, default=1, help="本次采样次数，默认一次")
    monitor.add_argument("--interval", type=positive, default=300, help="默认 300 秒，连续采样至少间隔 30 秒")
    monitor.add_argument("--pages", type=int, default=1, help="每次扫描的对局页数，0 表示只查榜")
    monitor.add_argument("--before", type=object_id)
    select.add_argument("--strategy", required=True, choices=("highest", "above", "below", "lowest"),
                        help="最高分、上一名、下一名、最低分。上一名和下一名按榜单名次计算")
    select.add_argument("--limit", type=positive, default=1, help="最高分或最低分策略的候选数量，默认 1")
    select.add_argument("--out", type=Path, help="候选清单 JSON，新文件")
    summary = commands.add_parser("report", help="离线汇总，只有明确核实的计分局才纳入胜负")
    summary.add_argument("folder", type=Path)
    summary.add_argument("--ranked-id", type=object_id, action="append", default=[],
                         help="已在平台确认计分的对局 ID。按报告区间逐个提供，可重复传参")
    summary.add_argument("--unranked-id", type=object_id, action="append", default=[])
    ladder_control.arguments(commands)
    args = parser.parse_args()
    if args.action in ("verify", "join", "leave", "history"):
        return ladder_control.execute(args)
    if args.action == "status":
        return status(args.bot_id)
    if args.action == "report":
        return report(args.folder, args.ranked_id, args.unranked_id)
    if args.action == "watch":
        if args.pages < 0 or (args.samples > 1 and args.interval < 30):
            parser.error("页数不能为负，连续采样至少间隔 30 秒")
        return watch(args)
    if args.strategy in ("above", "below") and args.limit != 1:
        parser.error("相邻名次只对应一名对手")
    result = plan(args)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
    return result


if __name__ == "__main__":
    sys.exit(run(main))
