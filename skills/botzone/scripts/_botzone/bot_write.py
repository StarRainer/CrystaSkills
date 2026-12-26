"""Coordinate previews and pending writes across all Bot management operations."""

import argparse
import hashlib
import json
from contextlib import contextmanager

from . import object_id, session
from .series import exclusive
from .session import Uncertain


class ApplyOnce(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("--apply 只能指定一次")
        setattr(namespace, self.dest, values)


def write_options(command):
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--apply", action=ApplyOnce, type=object_id, metavar="ACCOUNT_ID", help="核对账号与预览后提交一次")
    mode.add_argument("--reconcile", action="store_true", help="仅回查同一操作的待确认结果，不重发")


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


def creation_key(game, name):
    key = [game.strip().casefold(), name.strip().casefold()]
    return "c-" + hashlib.sha256(json.dumps(key).encode()).hexdigest()[:32]


def check_pending_create(folder, plan):
    # The platform may list a new bot even if the create response was lost.
    for path in folder.glob("c-*.json"):
        state = load_state(path, plan["account_id"])
        if state and state["pending"]:
            created = state["plan"]
            if created["game_id"] == plan["game_id"] and created["name"].casefold() == plan["name"].casefold():
                raise Uncertain("此 Bot 的创建尚未核实，请先用原 create 命令加 --reconcile 回查，勿继续操作")


@contextmanager
def locked_target(client, args):
    """One outstanding write per Bot. A different action cannot clear its state."""
    html = None if args.apply else client.html("/mybots")
    account = args.apply or client.identity(html)["account_id"]
    key = creation_key(args.game, args.name) if args.action == "create" else args.bot_id
    # Resolve redirected Windows profile paths before replacing files on the same volume.
    folder = session.location().parent.resolve() / "bot" / account
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (key + ".json")
    with exclusive(folder):
        state = load_state(path, account)
        if state and state["pending"]:
            plan = state["plan"]
            if plan["action"] != args.action or plan["bot_id"] != getattr(args, "bot_id", None):
                raise Uncertain("此目标有其他待确认操作，请先用原命令加 --reconcile 回查")
            if not args.reconcile:
                raise Uncertain("操作尚未核实，请用原命令去掉确认码和 --apply 账号ID 并加 --reconcile，勿重复执行")
        elif args.reconcile:
            raise ValueError("当前账号和目标没有待确认操作，请核对原运行环境、账号和目标")
        elif state and not args.apply:
            # Replacing a preview must invalidate its code even if new validation fails.
            path.unlink()
            state = None
        yield account, path, state, html
