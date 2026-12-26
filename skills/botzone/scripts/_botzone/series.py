"""Shared event helpers and read-only validation of legacy LocalAI series."""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import ID, timestamp


def eligible(info, candidate, game_id, account):
    return (info["game_id"] == game_id and info["disabled"] is False and info["ranked"] is True
            and info["author_id"] != account and info["author_id"] == candidate["author_id"]
            and info["version_id"] == candidate["copy_id"] and info["version"] == candidate["version"])


def schedule(plan):
    for pair in range(1, plan["pairs"] + 1):
        for index, bot in enumerate(plan["opponents"]):
            for seat in (0, 1):
                yield dict(pair=pair, seat=seat, opponent=index, copy_id=bot["copy_id"])


def fingerprint_plan(folder):
    return hashlib.sha256((folder / "lineup.json").read_bytes()).hexdigest()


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


def append(folder, event, **fields):
    row = dict(event=event, utc=timestamp(), **fields)
    with (folder / "events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row, ensure_ascii=True, allow_nan=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return row


@dataclass
class State:
    plan: dict
    done: int = 0
    active: str = ""
    pending: bool = False
    ids: set = field(default_factory=set)

    @property
    def total(self):
        return len(self.plan["opponents"]) * self.plan["pairs"] * 2

    def apply(self, row):
        event = row["event"]
        if row.get("seq") != self.done + 1 or self.done >= self.total:
            raise ValueError("日志序号异常，已停止")
        if event == "pending" and not (self.active or self.pending):
            self.pending = True
        elif event in ("rejected", "not_created") and self.pending:
            self.pending = False
        elif event == "created" and self.pending and re.fullmatch(ID, row["mid"]) and row["mid"] not in self.ids:
            self.pending = False
            self.active = row["mid"]
            self.ids.add(self.active)
        elif self.active and self.active == row.get("mid") and event in ("poll_retry", "move"):
            return
        elif self.active and self.active == row.get("mid") and event == "finished":
            self.active = ""
            self.done += 1
        else:
            raise ValueError("对局日志状态不一致，请核对原始记录")


def restore(folder):
    plan = json.loads((folder / "lineup.json").read_text(encoding="utf8"))
    result = State(plan)
    log = folder / "events.jsonl"
    with log.open("rb") as stream:
        if not stream.seek(0, os.SEEK_END):
            raise ValueError("事件日志为空，无法核对")
        stream.seek(-1, os.SEEK_END)
        if stream.read() != b"\n":
            raise ValueError("事件日志末行不完整，请核实平台记录和日志")
    with log.open(encoding="utf8") as stream:
        meta = json.loads(stream.readline())
        if plan["schema"] != 1 or meta.get("event") != "plan" or meta.get("sha256") != fingerprint_plan(folder):
            raise ValueError("原对战计划已变化，无法核对")
        turns = iter(schedule(plan))
        current = next(turns, None)
        for line in stream:
            row = json.loads(line)
            if not current or any(row.get(k) != v for k, v in current.items()):
                raise ValueError("对局日志与换色计划不匹配")
            result.apply(row)
            if row["event"] == "finished":
                current = next(turns, None)
    return result


def outcome(scores, seat):
    if not scores:
        return "aborted"
    if len(scores) != 2 or seat not in (0, 1):
        raise ValueError("对局结果与双人赛制不符")
    delta = scores[seat] - scores[1 - seat]
    return "win" if delta > 0 else "loss" if delta < 0 else "draw"
