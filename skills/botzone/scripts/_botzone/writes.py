"""Shared account confirmation, read-only recovery and protected preview storage."""

import argparse
import json
import os
from contextlib import contextmanager

from . import object_id, session


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


class BoundApply(Once):
    def __call__(self, parser, namespace, values, option_string=None):
        try:
            account = object_id(values[0])
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
        super().__call__(parser, namespace, account, option_string)
        namespace.preview_id = values[1]


def apply_option(mode, *, bind=False):
    if bind:
        mode.add_argument("--apply", action=BoundApply, nargs=2, metavar=("ACCOUNT_ID", "PREVIEW_ID"),
                          help="使用本次预览返回的账号和 preview_id 执行")
    else:
        mode.add_argument("--apply", action=Once, type=object_id, metavar="ACCOUNT_ID", help="核对账号与预览后提交一次")


def write_options(command, *, allow_dry_run=False, reconcile_group=None, bind=False):
    mode = command.add_mutually_exclusive_group()
    if allow_dry_run:
        mode.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    apply_option(mode, bind=bind)
    recovery = mode if reconcile_group is None else reconcile_group
    recovery.add_argument("--reconcile", action="store_true", help="仅回查同一操作的待确认结果，不重发")


@contextmanager
def exclusive(folder):
    """OS lock released on process exit, including an interrupted console."""
    with (folder / ".lock").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("已有其他进程正在操作此目录") from None
        yield


def bot_directory(account):
    folder = session.location().parent.resolve() / "bot" / account
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def pending_bots(folder, account):
    for path in sorted(folder.glob("*.json")):
        state = load_state(path, account)
        if state and state["pending"]:
            yield path, state


def ensure_available(folder, account, bot_id, game_id, name, *, original=None):
    """Keep both the name and the confirmed ID reserved until the operation is verified."""
    for path, state in pending_bots(folder, account):
        if path == original:
            continue
        plan = state["plan"]
        ids = (plan.get("bot_id"), state.get("response_id"), state.get("observed_id"))
        if ((bot_id and bot_id in ids)
                or (game_id and plan.get("game_id") == game_id and name
                    and plan["name"].strip().casefold() == name.strip().casefold())):
            action = plan["action"]
            raise session.Uncertain(f"此 Bot 的 {action} 尚未核实，请用 bot.py pending 查询并按原命令 --reconcile",
                                    error_code="PENDING_OPERATION", phase="preflight",
                                    next_command=["bot.py", "pending"])


def persist(path, state):
    session.save_protected(path, json.dumps(state, ensure_ascii=False, allow_nan=False).encode())


def save_state(path, plan, pending, response_id=None, **details):
    # One replaceable preview or unresolved request per target, never store source.
    state = dict(pending=pending, plan=plan, response_id=response_id, **details)
    persist(path, state)
    return state


def load_state(path, account):
    if path.is_symlink():
        raise ValueError("本地提交记录路径异常")
    if not path.exists():
        return None
    state = json.loads(session.protect(path.read_bytes(), decrypt=True))
    if type(state["pending"]) is not bool or state["plan"]["account_id"] != account:
        raise ValueError("本地提交记录与当前账号不符")
    return state
