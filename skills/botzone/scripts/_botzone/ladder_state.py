"""Serialize ladder operations per account and preserve pending requests across restarts."""

import json
import os
import re
from contextlib import contextmanager

from . import ID, timestamp
from .manual import temporary_profile
from . import previews, session
from .session import Uncertain
from .bots import inventory
from .writes import JOURNAL_FORMAT, bot_directory, ensure_available, exclusive, has_settings, invalid_pending, load_state, valid_id


def directory(account):
    if temporary_profile():
        raise ValueError("Windows 用户目录已重定向，请使用能持久保存会话和挑战记录的原环境。")
    return session.account_directory("ladder", account)


def append(folder, event, **fields):
    row = dict(event=event, utc=timestamp(), **fields)
    with (folder / "events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(json.dumps(dict(row, format=JOURNAL_FORMAT), ensure_ascii=True, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return row


def records(folder):
    """Validate challenge transitions and prevent receipt reuse."""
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
                if (not line.endswith("\n") or not isinstance(key, str) or not key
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
            if entry.pop("format", None) != JOURNAL_FORMAT or not re.fullmatch(r"[0-9a-f]{32}", entry["request_id"]):
                raise invalid_pending()
            bot = entry["bot"]
            if not has_settings(bot):
                raise invalid_pending()
            if (bot["author_id"] != account or not re.fullmatch(ID, bot["bot_id"])
                    or not re.fullmatch(ID, bot["version_id"])
                    or entry["event"] == "submitted" and not re.fullmatch(ID, entry["match_id"])):
                raise ValueError("待核验的挑战记录与账号或目标不符")
            pending.append(("challenge", bot["bot_id"], entry))
    switch = load_state(folder / "switch.json", account)
    if switch:
        plan = switch["plan"]
        leaving = plan.get("action") == "leave"
        if (plan.get("action") not in ("join", "leave") or not has_settings(plan)
                or not all(valid_id(plan.get(k)) for k in ("bot_id", "version_id", "game_id"))
                or type(plan.get("version")) is not int or plan["version"] < 0
                or plan.get("ranked") is not leaving or "ranked_version_id" not in plan
                or plan["ranked_version_id"] != (plan["version_id"] if leaving else None)):
            raise invalid_pending()
        pending.append((plan["action"], plan["bot_id"], plan))
    if len(pending) > 1:
        raise Uncertain("有多条未核实的天梯操作，无法唯一确定，请手动核对，勿重发。")
    return pending[0] if pending else None


def compatible(previous, current):
    # An authorized strategy follows the current roster. Never rebind a known
    # participant to a new version, even if the next preview changes the action.
    if any(previous.get(k) != current.get(k) for k in
           ("version_id", "version", "game_id", "simple_io", "persistent", "open_source")):
        return False
    return (previous.get("opponent_id") != current.get("opponent_id")
            or previous.get("opponent_version_id") == current.get("opponent_version_id"))


@contextmanager
def stable_bot(client, account, args, listing):
    # Also serialize recovery, which may complete a switch or a challenge.
    folder = bot_directory(account)
    with exclusive(folder):
        if args.apply:
            listing = client.require(account)
        if not args.reconcile:
            bot_id = args.bot_id
            rows = [row for row in inventory(listing) if row["bot_id"] == bot_id]
            row = rows[0] if len(rows) == 1 else {}
            ensure_available(folder, account, bot_id, row.get("game_id"), row.get("name"))
        yield listing


@contextmanager
def locked(client, args):
    """Keep the lock through the last read, submission and receipt handling."""
    account = args.apply
    listing = None
    if not account:
        listing = client.html("/mybots")
        account = client.identity(listing)["account_id"]
    folder = directory(account)
    with exclusive(folder), stable_bot(client, account, args, listing) as listing:
        pending = unresolved(folder, account)
        path = folder / (args.bot_id + ".json")
        slot = None
        if pending:
            action, bot_id, original = pending
            if not args.reconcile or (args.action, args.bot_id) != (action, bot_id):
                raise Uncertain(f"有待核实的天梯操作，请用 {action} {bot_id} --reconcile 回查，勿重发。",
                                error_code="PENDING_OPERATION", phase="preflight",
                                next_command=["ladder.py", action, bot_id, "--reconcile"])
        elif args.reconcile:
            raise ValueError("当前账号和 Bot 没有待核实的操作，请核对原电脑、会话与目标。")
        else:
            slot = previews.Preview(path, account, args.action, getattr(args, "choice", None))
            if args.apply:
                original = slot.take()
            else:
                slot.begin(replace_all=True)
                original = None
        yield account, listing, path, original, slot
