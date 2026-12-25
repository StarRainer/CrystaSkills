"""Serializable, single-table local AI series. Scheduling never depends on live ranks after planning."""

import hashlib
import json
import math
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import ID, page, timestamp
from .catalog import key, select_game
from .leaderboard import PAGE_SIZE, query
from .localai import FIRST, Cooldown, TransportError, decide, header, normalize
from .replay import analyze, json_field
from .versions import find_version, parse_versions, public_bot


def fingerprint(path):
    if (not path.is_file() or not os.access(path, os.X_OK)
            or (os.name == "nt" and path.suffix.lower() != ".exe")):
        raise ValueError("请指定受信任的本地可执行文件")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        if os.name == "nt" and stream.read(2) != b"MZ":
            raise ValueError("请选择有效的 Windows 可执行文件")
        stream.seek(0)
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def opponent(game, target, version):
    if not re.fullmatch(ID, target):
        # Detect ambiguous names across pages. An explicit Bot ID avoids this scan.
        found = []
        start = 1
        while True:
            rows = query(game["game_id"], PAGE_SIZE, start, allow_empty=start > 1)["bots"]
            found.extend(row["bot_id"] for row in rows if key(row["name"]) == key(target))
            if len(rows) < PAGE_SIZE:
                break
            start += PAGE_SIZE
        if len(found) != 1:
            raise ValueError("榜单名称重复或未找到，请指定 Bot ID")
        target = found[0]
    info = parse_versions(target, json.loads(page("/mybots/detail/" + target)))
    if info["game_id"] != game["game_id"]:
        raise ValueError("Bot 所属游戏与指定游戏不符")
    row = find_version(info, version)
    if row.get("disabled"):
        raise ValueError("指定的 Bot 版本已禁用")
    return dict(bot_id=target, name=info["name"], author=info["author"],
                copy_id=row["version_id"], version=row["version"], rank=None)


def eligible(info, candidate, game_id, account):
    return (info["game_id"] == game_id and info["disabled"] is False and info["ranked"] is True
            and info["author_id"] != account and info["author_id"] == candidate["author_id"]
            and info["version_id"] == candidate["copy_id"] and info["version"] == candidate["version"])


def ladder_roster(args, game):
    data = json.loads(args.ladder_plan.read_text(encoding="utf8"))
    me = data["bot"]
    if (data["kind"] != "ladder_candidates" or data["schema"] != 1 or data["target_reached"]
            or me["game_id"] != game["game_id"] or me["author_id"] != args.account
            or not data["candidates"] or args.version is not None or args.start != 1):
        raise ValueError("天梯清单与账号、游戏或范围不符")
    opponents = []
    seen = set()
    for candidate in data["candidates"]:
        bid = candidate["bot_id"]
        if bid in seen or bid == me["bot_id"]:
            raise ValueError("天梯清单存在重复或自身 Bot")
        seen.add(bid)
        info = public_bot(bid)
        if not eligible(info, candidate, game["game_id"], args.account):
            raise ValueError(f"候选 {bid} 的游戏、作者、上榜状态或版本发生变化")
        opponents.append(dict(bot_id=bid, name=info["name"], author=info["author"], rank=candidate["rank"],
                              version=info["version"], copy_id=info["version_id"]))
    return opponents


def make_plan(args):
    digest = fingerprint(args.engine)
    if getattr(args, "ladder_plan", None):
        game = select_game(args.game)
        opponents = ladder_roster(args, game)
    elif args.top is not None:
        if args.version is not None:
            raise ValueError("--version 仅适用于 --opponent")
        game = query(args.game, args.top, args.start)
        if len(game["bots"]) != args.top:
            raise ValueError("排行榜数量不足，请核实对手范围")
        opponents = [{k: b[k] for k in ("rank", "bot_id", "copy_id", "name", "author", "version")}
                     for b in game["bots"]]
    else:
        if args.start != 1:
            raise ValueError("--start 仅适用于排行榜")
        game = select_game(args.game)
        opponents = [opponent(game, args.opponent, args.version or "latest")]
    protocol = args.protocol or ("amazons" if game["game"] == "Amazons" else "simple")
    if protocol == "amazons" and game["game"] != "Amazons":
        raise ValueError("Amazons 适配器不能用于其他游戏")
    return {"schema": 1, "game": header(game["game"]), "game_id": game["game_id"],
            "fetched_at": timestamp(), "account_id": args.account, "engine_sha256": digest,
            "protocol": protocol, "timeout_ms": args.timeout_ms, "pairs": args.pairs,
            "opponents": opponents}


def schedule(plan):
    for pair in range(1, plan["pairs"] + 1):
        for index, bot in enumerate(plan["opponents"]):
            for seat in (0, 1):
                yield dict(pair=pair, seat=seat, opponent=index, copy_id=bot["copy_id"])


def save_plan(folder, plan):
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    (folder / ".gitignore").write_text("*\n", encoding="ascii")
    (folder / "lineup.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf8")
    append(folder, "plan", sha256=fingerprint_plan(folder))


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
            raise ValueError("这个目录已有对战进程") from None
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
    after: float = 0
    history: list = field(default_factory=list)
    ids: set = field(default_factory=set)

    @property
    def total(self):
        return len(self.plan["opponents"]) * self.plan["pairs"] * 2

    def summary(self):
        return dict(planned=self.total, finished=self.done, active=self.active or None,
                    uncertain=self.pending, remaining=self.total - len(self.ids))

    def apply(self, row):
        event = row["event"]
        if row.get("seq") != self.done + 1 or self.done >= self.total:
            raise ValueError("日志序号异常，已停止")
        if event == "pending" and not (self.active or self.pending):
            self.pending = True
        elif event in ("rejected", "not_created") and self.pending:
            self.pending = False
            self.after = row.get("retry_at", 0)
        elif event == "created" and self.pending and re.fullmatch(ID, row["mid"]) and row["mid"] not in self.ids:
            self.pending = False
            self.active = row["mid"]
            self.ids.add(self.active)
        elif self.active and self.active == row.get("mid") and event == "poll_retry":
            return
        elif self.active and self.active == row.get("mid") and event == "move":
            self.history.append((row["req"], row["res"]))
        elif self.active and self.active == row.get("mid") and event == "finished":
            self.active = ""
            self.history.clear()
            self.done += 1
        else:
            raise ValueError("对局日志状态不一致，禁止重复开局")


def restore(folder):
    plan = json.loads((folder / "lineup.json").read_text(encoding="utf8"))
    result = State(plan)
    log = folder / "events.jsonl"
    with log.open("rb") as stream:
        if not stream.seek(0, os.SEEK_END):
            raise ValueError("事件日志为空，禁止恢复")
        stream.seek(-1, os.SEEK_END)
        if stream.read() != b"\n":
            raise ValueError("事件日志末行不完整，请核实平台记录和日志后再恢复")
    with log.open(encoding="utf8") as stream:
        meta = json.loads(stream.readline())
        if plan["schema"] != 1 or meta.get("event") != "plan" or meta.get("sha256") != fingerprint_plan(folder):
            raise ValueError("原对战计划已变化，停止恢复")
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


def verify_players(html, plan, slot, *, manual=False, confirmed=False):
    people = json_field(html, "playerNames")
    if len(people) != 2:
        raise ValueError("仅支持双人对局")
    local, other = people[slot["seat"]], people[1 - slot["seat"]]
    bot = plan["opponents"][slot["opponent"]]
    account = plan["account_id"]
    identity = local.get("id")
    if identity:
        matches_account = identity == account
    else:
        matches_account = local.get("imgid") == "/avatar/" + account + ".png"
    if not matches_account:
        raise ValueError("无法确认回放中的本地 AI 账号或席位")
    if other.get("name") != "[{}]{}".format(bot["author"], bot["name"]):
        raise ValueError("对手身份与计划不符")
    if other.get("id") and other["id"] != slot["copy_id"]:
        raise ValueError("对手版本与计划不符")
    if manual and not other.get("id") and not confirmed:
        raise ValueError("回放缺少版本 ID，请人工核对版本和场次后加 --confirm-version")


def recover_score(mid, plan, slot):
    try:
        # Avoid a long public page read while the next move may already be waiting.
        html = page("/match/" + mid, timeout=2)
        result = analyze(html, mid)
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    verify_players(html, plan, slot)
    scores = [p["score"] for p in result["players"]]
    if not all(type(s) in (int, float) and math.isfinite(s) for s in scores):
        raise ValueError("回放缺少有效比分")
    return slot["seat"], scores


def outcome(scores, seat):
    if not scores:
        return "aborted"
    if len(scores) != 2 or seat not in (0, 1):
        raise ValueError("对局结果与双人赛制不符")
    delta = scores[seat] - scores[1 - seat]
    return "win" if delta > 0 else "loss" if delta < 0 else "draw"


class Series:
    def __init__(self, folder, engine, client, state):
        self.folder, self.engine, self.client = folder, engine, client
        self.state = state
        self.plan = state.plan
        self.slot = None

    def event(self, event, **fields):
        row = dict(event=event, seq=self.state.done + 1, **self.slot, **fields)
        self.state.apply(row)
        append(self.folder, **row)

    def begin(self):
        attempts = 0
        while not self.state.active:
            if (self.folder / "STOP").exists():
                return False
            wait = self.state.after - time.time()
            if wait > 0:
                time.sleep(min(wait, 1))
                continue
            if fingerprint(self.engine) != self.plan["engine_sha256"]:
                raise ValueError("本地引擎已变更")
            if (self.folder / "STOP").exists():
                return False
            self.event("pending")
            if (self.folder / "STOP").exists():
                self.event("not_created")
                return False
            try:
                mid = self.client.create(self.plan["game"], self.slot["seat"], self.slot["copy_id"])
            except Cooldown as delay:
                self.event("rejected", retry_at=time.time() + delay.args[0])
                attempts += 1
                if attempts >= 4:
                    raise ValueError("平台重复要求等待，请稍后恢复") from None
            except PermissionError:
                self.event("rejected")
                raise
            except TransportError:
                raise ValueError("开局结果未知，先核对我的对局再用 resolve 处理") from None
            else:
                self.event("created", mid=mid)
        return True

    def finish(self, scores, seat, source):
        if scores and seat != self.slot["seat"]:
            raise ValueError("平台返回的席位与计划不符")
        result = outcome(scores, seat)
        self.event("finished", mid=self.state.active, result=result, score=scores, source=source)
        if not scores:
            raise ValueError("对局意外终止，已暂停后续开局")

    def play(self, resumed):
        mid, history = self.state.active, self.state.history
        reply, misses, repeats = None, 0, 0
        if resumed:
            final = recover_score(mid, self.plan, self.slot)
            if final:
                self.finish(final[1], final[0], "replay")
                return
        while True:
            start = time.monotonic()
            reason = "idle"
            try:
                request, final = self.client.poll(mid, reply)
            except TransportError:
                reason = "connection"
                request = final = None
            poll_ms = round((time.monotonic() - start) * 1000)
            reply = None
            if final:
                self.finish(final[1], final[0], "localai")
                return
            if request is None:
                misses += 1
                self.event("poll_retry", mid=mid, reason=reason, poll_ms=poll_ms)
                final = recover_score(mid, self.plan, self.slot)
                if final:
                    self.finish(final[1], final[0], "replay")
                    return
                if misses >= 6:
                    raise ValueError("暂未取得终局或下一手，请恢复当前对局")
                time.sleep(1)
                continue
            protocol = self.plan["protocol"]
            request = normalize(request, protocol)
            if history and history[-1][0] == request and (resumed or misses or protocol == "amazons"):
                repeats += 1
                self.event("poll_retry", mid=mid, reason="repeated_move", poll_ms=poll_ms)
                if repeats > 3:
                    raise ValueError("同一步请求连续重复，已暂停，请核实当前对局")
                if repeats > 1:
                    time.sleep(0.25 * (repeats - 1))
                reply = history[-1][1]
                misses, resumed = 0, False
                continue
            misses, resumed, repeats = 0, False, 0
            if protocol == "amazons" and (request == FIRST) != (not history and self.slot["seat"] == 0):
                raise ValueError("首手与计划执色不符")
            start = time.monotonic()
            reply = decide(self.engine, history, request, protocol, self.plan["timeout_ms"])
            self.event("move", mid=mid, req=request, res=reply, poll_ms=poll_ms,
                       local_ms=round((time.monotonic() - start) * 1000))

    def run(self):
        if self.state.pending:
            raise ValueError("存在未核实的开局，请先使用 resolve")
        try:
            for seq, slot in enumerate(schedule(self.plan), 1):
                if seq <= self.state.done:
                    continue
                self.slot = slot
                resumed = bool(self.state.active)
                if not self.begin():
                    break
                self.play(resumed)
        finally:
            self.client.close()
        return self.state.summary()
