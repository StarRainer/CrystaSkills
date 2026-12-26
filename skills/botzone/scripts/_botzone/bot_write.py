"""Coordinate previews and pending writes across all Bot management operations."""

import hashlib
import json
from contextlib import contextmanager

from .writes import bot_directory, load_state
from .series import exclusive
from .session import Uncertain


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
    folder = bot_directory(account)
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
