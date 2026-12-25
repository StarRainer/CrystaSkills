"""Schedule paired games between a trusted local engine and Botzone versions."""

import argparse
import os
import sys
from itertools import islice
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import object_id, page, positive, run
from _botzone.localai import Client, credential
from _botzone.series import (
    Series, append, exclusive, fingerprint, make_plan, restore, save_plan, schedule, verify_players,
)


def commands():
    parser = argparse.ArgumentParser(description="预览或运行本机程序与线上 Bot 的换色赛程。只查进度用 status。")
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("run", help="加 --dry-run 只预览，省略会实际开局",
                           description="加 --dry-run 只保存预览，省略会实际开局。预览后按授权在同一目录执行 resume。")
    start.add_argument("--game", required=True)
    target = start.add_mutually_exclusive_group(required=True)
    target.add_argument("--top", type=positive, help="选取榜单上指定数量的在榜版本")
    target.add_argument("--ladder-plan", type=Path, help="从天梯候选生成换色预览，须同时指定 --dry-run")
    target.add_argument("--opponent", help="完整 Bot ID 或排行榜上的唯一名称")
    start.add_argument("--start", type=positive, default=1)
    start.add_argument("--version", help="仅配合 --opponent，填数字版本号或复制 ID，默认最新提交")
    start.add_argument("--pairs", type=positive, default=1, help="每名对手的换色轮数，每轮两局")
    start.add_argument("--protocol", choices=["amazons", "simple", "json"])
    start.add_argument("--timeout-ms", default=10000, type=positive)
    start.add_argument("--out", type=Path, required=True)
    start.add_argument("--dry-run", action="store_true", help="固定对手、版本和顺序，不开局")
    resume = sub.add_parser("resume", help="启动或继续已有计划，可能实际开局",
                            description="将实际开局。先在同一目录运行 status，核对 lineup.json、对手和计划局数。")
    for cmd in (start, resume):
        cmd.add_argument("--engine", type=Path, required=True)
        cmd.add_argument("--account", type=object_id, default=os.getenv("BOTZONE_USER_ID"),
                         help="本机玩家的账号 ID，也可设置 BOTZONE_USER_ID")
    status = sub.add_parser("status", help="离线查进度，不续跑",
                            description="只读本地日志。finished 包含中止局，remaining 只统计未登记对局 ID 的场次。")
    stop = sub.add_parser("stop", help="当前对局结束后停止")
    resolve = sub.add_parser("resolve", help="人工核对后处理结果未知的开局")
    resolve.add_argument("--confirm-version", action="store_true", help="已人工确认该局的对手版本与清单一致")
    choice = resolve.add_mutually_exclusive_group(required=True)
    choice.add_argument("--match-id", type=object_id)
    choice.add_argument("--not-created", action="store_true", help="已在平台确认没有创建对局")
    for cmd in (resume, status, stop, resolve):
        cmd.add_argument("out", type=Path, help="原计划的 --out 目录")
    if any(a.split("=")[0] in ("--key", "--secret", "--token", "--cookie", "--localai-key") for a in sys.argv[1:]):
        parser.error("不要将密钥或 Cookie 放在命令行中")
    args = parser.parse_args()
    if args.action == "run" and args.ladder_plan and not args.dry_run:
        parser.error("请先用 --dry-run 核实天梯清单，再用 resume 执行已授权的本地对局")
    if args.action == "resolve" and args.confirm_version and not args.match_id:
        parser.error("--confirm-version 仅适用于 --match-id")
    if args.action in ("run", "resume") and not args.account:
        parser.error("请通过 --account 或 BOTZONE_USER_ID 指定账号 ID")
    return args


def main():
    os.environ.pop("BOTZONE_COOKIE", None)
    args = commands()
    folder = args.out
    if args.action == "run":
        plan = make_plan(args)
        save_plan(folder, plan)
        if args.dry_run:
            return dict(plan=plan, **restore(folder).summary())
    if args.action == "stop":
        if not (folder / "lineup.json").is_file():
            raise ValueError("找不到对战计划")
        (folder / "STOP").touch()
        return {"stop_requested": True}
    if args.action == "status":
        return dict(stop_requested=(folder / "STOP").exists(), **restore(folder).summary())

    with exclusive(folder):
        if args.action == "resume":
            (folder / "STOP").unlink(missing_ok=True)
        state = restore(folder)
        plan = state.plan
        if args.action == "resolve":
            if not state.pending:
                raise ValueError("没有结果未知的开局")
            slot = next(islice(schedule(plan), state.done, None))
            if args.match_id:
                if args.match_id in state.ids:
                    raise ValueError("该对局已登记")
                verify_players(page("/match/" + args.match_id), plan, slot, manual=True, confirmed=args.confirm_version)
                append(folder, "created", seq=state.done + 1, **slot, mid=args.match_id, source="manual")
            else:
                append(folder, "not_created", seq=state.done + 1, **slot)
            return restore(folder).summary()
        if args.account != plan["account_id"] or fingerprint(args.engine) != plan["engine_sha256"]:
            raise ValueError("账号或引擎与计划不符")
        if state.pending:
            raise ValueError("开局结果未知，请先使用 resolve")
        if state.done == state.total:
            return state.summary()
        client = Client(args.account, credential())
        return Series(folder, args.engine.resolve(), client, state).run()


if __name__ == "__main__":
    sys.exit(run(main))
