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


def write_options(command, *, allow_dry_run=False, reconcile_group=None):
    mode = command.add_mutually_exclusive_group()
    if allow_dry_run:
        mode.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--apply", action=Once, type=object_id, metavar="ACCOUNT_ID", help="核对账号与预览后提交一次")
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


def save_state(path, plan, pending, response_id=None):
    # One replaceable preview or unresolved request per target, never store source.
    data = json.dumps(dict(pending=pending, plan=plan, response_id=response_id), ensure_ascii=False).encode()
    session.save_protected(path, data)


def load_state(path, account):
    if path.is_symlink():
        raise ValueError("本地提交记录路径异常")
    if not path.exists():
        return None
    state = json.loads(session.protect(path.read_bytes(), decrypt=True))
    if type(state["pending"]) is not bool or state["plan"]["account_id"] != account:
        raise ValueError("本地提交记录与当前账号不符")
    return state
