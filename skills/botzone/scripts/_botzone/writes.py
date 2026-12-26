"""Shared account confirmation, read-only recovery and protected preview storage."""

import argparse
import json
import os
import re
from contextlib import contextmanager

from . import ID, object_id, session

JOURNAL_FORMAT = "botzone-v1"


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


def apply_option(mode):
    mode.add_argument("--apply", action=Once, type=object_id, metavar="ACCOUNT_ID", help="先在同一终端或任务中预览，核对账号后提交一次")


def write_options(command, *, reconcile_group=None):
    mode = command.add_mutually_exclusive_group()
    apply_option(mode)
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


def invalid_pending():
    return session.Uncertain("无法识别待确认记录，已停止。请保留记录，人工核实原账号、目标和线上结果，勿重发。",
                             error_code="INVALID_PENDING", phase="preflight")


def has_settings(record):
    return isinstance(record, dict) and all(type(record.get(k)) is bool
                                            for k in ("simple_io", "persistent", "open_source"))


def load_bot(path, account):
    state = load_state(path, account)
    if state is None:
        return None
    plan = state["plan"]
    action = plan.get("action")
    if action in ("create", "publish"):
        required = {"base_version_id", "expected_version", "language", "description", "bytes"}
        valid = (required <= plan.keys() and has_settings(plan)
                 and re.fullmatch(r"[0-9a-f]{64}", str(plan.get("sha256")))
                 and re.fullmatch(r"release-[0-9a-f]{24}", str(state.get("operation_id"))))
    elif action in ("edit", "delete"):
        ids = plan.get("version_ids")
        valid = (isinstance(ids, list) and bool(ids) and len(ids) == plan.get("version_count")
                 and has_settings(plan.get("settings", {}))
                 and (action == "delete" or has_settings(plan.get("after", {}))))
    else:
        valid = False
    if (not valid or "bot_id" not in plan or not plan.get("game_id") or not plan.get("name")
            or state.get("repair_status") not in (None, "sending", "submitted", "rejected")
            or state.get("response_id") is not None and not re.fullmatch(ID, str(state["response_id"]))):
        raise invalid_pending()
    return state


def pending_bots(folder, account):
    for path in sorted(folder.glob("*.json")):
        state = load_bot(path, account)
        if state:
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


def save_pending(path, plan, **details):
    state = dict(format=JOURNAL_FORMAT, pending=True, plan=plan, **details)
    persist(path, state)
    return state


def load_state(path, account, *, pending=True):
    if path.is_symlink():
        raise ValueError("本地提交记录路径异常")
    if not path.exists():
        return None
    try:
        state = json.loads(session.protect(path.read_bytes(), decrypt=True))
        if state["pending"] is pending and state["plan"]["account_id"] == account:
            if not pending or state.get("format") == JOURNAL_FORMAT:
                return state
    except (ValueError, KeyError, TypeError):
        pass
    if pending:
        raise invalid_pending()
    raise ValueError("本地预览记录异常，请核实账号与运行环境")
