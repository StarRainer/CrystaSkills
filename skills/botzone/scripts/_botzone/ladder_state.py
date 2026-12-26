"""Serialize ladder operations per account and preserve pending requests across restarts."""

import json
import os
import re
from secrets import token_hex
from contextlib import contextmanager

from . import ID, timestamp
from .manual import temporary_profile
from . import session
from .session import Uncertain
from .bots import inventory
from .writes import bot_directory, ensure_available, exclusive, load_state, save_state


def directory(account):
    if temporary_profile():
        raise ValueError("Windows 用户目录已重定向，请使用能持久保存会话和挑战记录的原环境。")
    return session.location().parent.resolve() / "ladder" / account


def append(folder, event, **fields):
    row = dict(event=event, utc=timestamp(), **fields)
    with (folder / "events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row, ensure_ascii=True, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return row


def records(folder):
    """Read both legacy user-assigned and automatically generated request IDs."""
    path = folder / "events.jsonl"
    latest = {}
    receipts = {}
    if path.is_symlink():
        raise ValueError("挑战记录路径异常")
    if path.exists():
        with path.open(encoding="utf8") as log:
            for line in log:
                entry = json.loads(line)
                key = entry["request_id"]
                if (not line.endswith("\n") or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key)
                        or entry["event"] not in ("sending", "submitted", "verified", "rejected")):
                    raise ValueError("挑战记录异常，请手动核对，勿重复开局。")
                event = entry["event"]
                has_receipt = event in ("submitted", "verified")
                if (("submitted" in entry and entry["submitted"] is not has_receipt)
                        or entry.get("ranked_confirmed", False) is not (event == "verified")
                        or entry.get("finished", False) is not (event == "verified")
                        or ("match_id" in entry) != has_receipt):
                    raise ValueError("挑战状态和回执不一致，请手动核对")
                previous = latest.get(key)
                if previous:
                    allowed = {"sending": ("submitted", "rejected"), "submitted": ("verified",)}
                    if (entry["event"] not in allowed.get(previous["event"], ())
                            or any(entry.get(k) != previous.get(k) for k in ("bot", "opponent", "strategy", "before"))
                            or previous.get("match_id") and previous["match_id"] != entry.get("match_id")):
                        raise ValueError("同一挑战的目标、回执或状态不一致，请手动核对")
                if has_receipt:
                    mid = entry["match_id"]
                    if (not re.fullmatch(ID, mid) or mid in entry["before"]
                            or receipts.setdefault(mid, key) != key):
                        raise ValueError("挑战回执已使用或与原记录冲突，请手动核对")
                latest[key] = entry
    return latest


def unresolved(folder, account):
    pending = []
    for entry in records(folder).values():
        if entry["event"] in ("sending", "submitted"):
            bot = entry["bot"]
            if (bot["author_id"] != account or not re.fullmatch(ID, bot["bot_id"])
                    or not re.fullmatch(ID, bot["version_id"])
                    or entry["event"] == "submitted" and not re.fullmatch(ID, entry["match_id"])):
                raise ValueError("待核验的挑战记录与账号或目标不符")
            pending.append(("challenge", bot["bot_id"], entry))
    switch = load_state(folder / "switch.json", account)
    if switch:
        plan = switch["plan"]
        if not switch["pending"] or plan["action"] not in ("join", "leave"):
            raise ValueError("天梯切换记录异常")
        pending.append((plan["action"], plan["bot_id"], plan))
    if len(pending) > 1:
        raise Uncertain("有多条未核实的天梯操作，无法唯一确定，请手动核对，勿重发。")
    return pending[0] if pending else None


def save_preview(path, plan, previous):
    # Two windows must not silently rebind the same command to a newer version.
    if previous:
        changed = any(previous[k] != plan[k] for k in ("version_id", "version", "game_id"))
        if previous.get("opponent_id") == plan.get("opponent_id"):
            changed |= previous.get("opponent_version_id") != plan.get("opponent_version_id")
        if changed:
            raise ValueError("两次预览间版本或游戏已变化，原预览已失效，请核对后重新预览")
    preview_id = "ladder-" + token_hex(12)
    save_state(path, plan, False, preview_id=preview_id)
    return preview_id


@contextmanager
def stable_bot(account, bot_id, listing, reconcile):
    # Also serialize recovery, which may complete a switch or a challenge.
    folder = bot_directory(account)
    with exclusive(folder):
        if not reconcile:
            rows = [row for row in inventory(listing) if row["bot_id"] == bot_id]
            row = rows[0] if len(rows) == 1 else {}
            ensure_available(folder, account, bot_id, row.get("game_id"), row.get("name"))
        yield


@contextmanager
def locked(client, args):
    """Keep the lock through the last read, submission and receipt handling."""
    if args.apply:
        account = args.apply
        listing = client.require(account)
    else:
        listing = client.html("/mybots")
        account = client.identity(listing)["account_id"]
    folder = directory(account)
    folder.mkdir(exist_ok=True, mode=0o700, parents=True)
    with exclusive(folder), stable_bot(account, args.bot_id, listing, args.reconcile):
        pending = unresolved(folder, account)
        path = folder / (args.bot_id + ".json")
        if pending:
            action, bot_id, original = pending
            if not args.reconcile or (args.action, args.bot_id) != (action, bot_id):
                raise Uncertain(f"有待核实的天梯操作，请用 {action} {bot_id} --reconcile 回查，勿重发。")
        elif args.reconcile:
            raise ValueError("当前账号和 Bot 没有待核实的操作，请核对原电脑、会话与目标。")
        elif args.apply:
            state = load_state(path, account)
            if (not state or state["pending"] or state["plan"]["bot_id"] != args.bot_id
                    or state["plan"]["action"] != args.action):
                raise ValueError("请先预览同一账号、Bot 和操作")
            if state.get("preview_id") != args.preview_id:
                raise ValueError("天梯预览编号不匹配，请重新核对本次账号、版本和操作")
            original = state["plan"]
            # A preview is single-use, even if revalidation fails or the process exits.
            path.unlink()
        else:
            state = load_state(path, account)
            original = state["plan"] if state else None
            path.unlink(missing_ok=True)
        yield account, listing, path, original
