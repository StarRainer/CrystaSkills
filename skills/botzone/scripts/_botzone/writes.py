"""Shared account confirmation, read-only recovery and protected preview storage."""

import argparse
import hashlib
import json
import os
import re
from contextlib import contextmanager

from . import ID, object_id, session

JOURNAL_FORMAT = "botzone-v1"


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"Specify {option_string} only once.")
        setattr(namespace, self.dest, values)


def apply_option(mode):
    mode.add_argument("--apply", action=Once, type=object_id, metavar="ACCOUNT_ID",
                      help="Preview in the same terminal or task first. Verify the account and submit once.")


def write_options(command, *, reconcile_group=None):
    mode = command.add_mutually_exclusive_group()
    apply_option(mode)
    recovery = mode if reconcile_group is None else reconcile_group
    recovery.add_argument("--reconcile", action="store_true",
                          help="Check the pending result of the same operation without resubmitting")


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
            raise ValueError("Another process is using this directory.") from None
        yield


def bot_directory(account):
    return session.account_directory("bot", account)


def invalid_pending():
    return session.Uncertain("Unrecognized pending record. Keep it and manually verify the original account, "
                             "target and online result. Do not resubmit.",
                             error_code="INVALID_PENDING", phase="preflight")


def has_settings(record):
    return isinstance(record, dict) and all(type(record.get(k)) is bool
                                            for k in ("simple_io", "persistent", "open_source"))


def journal_paths(folder):
    # glob can silently ignore unreadable directories and match different names on each OS.
    for path in sorted(folder.iterdir()):
        if path.suffix.casefold() == ".json":
            if path.suffix != ".json" or path.is_symlink() or not path.is_file():
                raise invalid_pending()
            yield path


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(ID, value))


def has_digest(plan):
    return (type(plan.get("bytes")) is int and plan["bytes"] >= 0
            and isinstance(plan.get("sha256"), str) and bool(re.fullmatch(r"[0-9a-f]{64}", plan["sha256"])))


def creation_key(game, name):
    key = [game.strip().casefold(), name.strip().casefold()]
    return "c-" + hashlib.sha256(json.dumps(key).encode()).hexdigest()[:32]


def load_bot(path, account):
    state = load_state(path, account)
    if state is None:
        return None
    plan = state["plan"]
    action = plan.get("action")
    if (not valid_id(plan.get("game_id")) or not isinstance(plan.get("name"), str) or not plan["name"]
            or state.get("repair_status") not in (None, "sending", "submitted", "rejected")
            or any(state.get(k) is not None and not valid_id(state[k]) for k in ("response_id", "observed_id"))):
        raise invalid_pending()
    if action == "create":
        game = plan.get("game")
        if (not isinstance(game, str) or not game or plan.get("bot_id", False) is not None
                or path.stem != creation_key(game, plan["name"])):
            raise invalid_pending()
    elif not valid_id(plan.get("bot_id")) or path.stem != plan["bot_id"]:
        raise invalid_pending()
    if action in ("create", "publish"):
        base = plan.get("base_version_id")
        version = plan.get("expected_version")
        valid = (has_settings(plan) and has_digest(plan) and plan.get("language") and plan.get("description")
                 and type(version) is int and "base_version_id" in plan
                 and (base is None and version == 0 if action == "create" else valid_id(base) and version > 0)
                 and re.fullmatch(r"release-[0-9a-f]{24}", str(state.get("operation_id"))))
    elif action in ("edit", "delete"):
        ids = plan.get("version_ids")
        valid = (isinstance(ids, list) and bool(ids) and len(ids) == plan.get("version_count")
                 and all(map(valid_id, ids)) and plan.get("version_id") in ids
                 and has_settings(plan.get("settings"))
                 and (action == "delete" or has_settings(plan.get("after"))))
    else:
        valid = False
    if not valid:
        raise invalid_pending()
    return state


def pending_bots(folder, account):
    for path in journal_paths(folder):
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
            raise session.Uncertain(f"This Bot has a pending {action} operation. "
                                    "Check bot.py pending and use the original command with --reconcile.",
                                    error_code="PENDING_OPERATION", phase="preflight",
                                    next_command=["bot.py", "pending"])


def persist(path, state):
    session.save_protected(path, json.dumps(state, ensure_ascii=False, allow_nan=False).encode())


def save_pending(path, plan, **details):
    state = dict(format=JOURNAL_FORMAT, pending=True, plan=plan, **details)
    persist(path, state)
    return state


def load_state(path, account, *, pending=True):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Invalid path for the local submission record.")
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
    raise ValueError("Invalid local preview record. Verify the account and environment.")
