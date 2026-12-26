"""Run one local AI in a Botzone match, or manage its separate key."""

import argparse
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import object_id, run
from _botzone.localai.auth import check, configure, status as key_status
from _botzone.localai.play import play


class LocalAIParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse can echo a misplaced secret as an unrecognized argument.
        if sys.argv[1:2] == ["key"]:
            message = "请核对用法（见 key --help）。密钥只能在终端提示时输入。"
        super().error(message)


def key_target(value):
    return value if value in ("status", "check", "clear") else object_id(value)


def arguments():
    parser = LocalAIParser(description="本机 AI 单局对战与密钥管理。")
    sub = parser.add_subparsers(dest="action", required=True)
    key = sub.add_parser("key", help="单独管理本机 LocalAI 密钥，不开局",
                         usage="%(prog)s [ACCOUNT_ID] | %(prog)s status | %(prog)s check | %(prog)s clear [ACCOUNT_ID]",
                         description="key 由本人手动输入后保存。Linux 和 macOS 使用 0600 未加密文件，Windows 使用 DPAPI。check 核对登录账号、对战账号和密钥来源，不开局。账号冲突时先停下核对。仅在用户要求清除时用 key clear ACCOUNT_ID。")
    key.add_argument("target", nargs="?", type=key_target, metavar="ACCOUNT_ID 或操作",
                     help="指定账号 ID，或用 status 离线查配置、check 核对对战账号、clear 清除本机副本")
    key.add_argument("account", nargs="?", type=object_id, metavar="ACCOUNT_ID", help="clear 的目标账号")
    match = sub.add_parser("play", help="按席位顺序实际创建一局",
                           description="实际创建一局。玩家依次占用席位 0、1、2……，其中恰好一个 me。")
    match.add_argument("game", metavar="GAME", help="Botzone 游戏名称")
    match.add_argument("engine", type=Path, metavar="ENGINE", help="受信任的本地可执行文件路径")
    match.add_argument("protocol", choices=("simple", "json"), help="本地程序的交互格式，必填")
    match.add_argument("players", type=lambda v: v if v == "me" else object_id(v), nargs="+",
                       metavar="PLAYER", help="me 代表本机，其余填完整 Bot ID，人数取决于游戏")
    if any(a.split("=")[0] in ("--key", "--secret", "--token", "--cookie", "--localai-key") for a in sys.argv[1:]):
        parser.error("不要将密钥或 Cookie 放在命令行中")
    args = parser.parse_args()
    if args.action == "key" and args.account and args.target != "clear":
        key.error("只有 clear 后可指定账号")
    if args.action == "play" and (args.players.count("me") != 1 or len(args.players) < 2):
        match.error("请按席位顺序填写一个 me 和至少一个 Bot ID")
    return args


def main():
    args = arguments()
    if args.action == "key":
        if args.target == "status":
            return key_status()
        if args.target == "check":
            return check()
        if args.target == "clear":
            return configure(args.account, clear=True)
        return configure(args.target)

    return play(args.game, args.engine, args.protocol, args.players)


if __name__ == "__main__":
    if os.name == "posix" and sys.argv[1:2] == ["play"]:
        # Route terminal closure and scheduler shutdown through asyncio's Ctrl-C cleanup.
        # Background shells can inherit SIG_IGN, which would also disable asyncio cancellation.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        for sig in (signal.SIGHUP, signal.SIGTERM):
            signal.signal(sig, lambda *_: signal.raise_signal(signal.SIGINT))
    sys.exit(run(main))
