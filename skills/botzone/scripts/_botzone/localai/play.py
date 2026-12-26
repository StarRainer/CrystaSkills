"""Validate the lineup and relay one match. Never retry a creation request."""

import asyncio
import sys
import time
from contextlib import closing

from .. import SITE
from ..catalog import select_game
from ..versions import public_bot
from .auth import play_credentials
from .client import Client, Cooldown, TransportError
from .engine import Engine, executable


def lineup(game, players):
    if players.count("me") != 1 or len(players) < 2:
        raise ValueError("需要一个 me 和至少一个 Bot ID")
    low, high = game.get("min_players"), game.get("max_players")
    if not low or not high or low > high:
        raise ValueError("无法从平台核实游戏人数，尚未开局")
    if not low <= len(players) <= high:
        expected = str(low) if low == high else f"{low} 至 {high}"
        raise ValueError(f"{game['game']} 需要 {expected} 名玩家，当前有 {len(players)} 名")
    bots = {}
    seats = []
    for seat, player in enumerate(players):
        if player == "me":
            seats.append(dict(seat=seat, player=player))
            continue
        if player not in bots:
            bots[player] = public_bot(player)
        bot = bots[player]
        if bot["game_id"] != game["game_id"] or bot["disabled"] is not False:
            raise ValueError(f"席位 {seat} 的 Bot 与游戏不符或最新版本不可用")
        seats.append(dict(seat=seat, player=player, version=bot["version"], version_id=bot["version_id"]))
    return seats


def result(seat, count, final):
    reported_seat, scores = final
    if not scores:
        return dict(result="aborted", scores=[], rank=None)
    if reported_seat != seat or len(scores) != count:
        raise ValueError("平台返回的本机席位或人数与开局不符，请核实回放")
    local = scores[seat]
    outcome = "finished"
    if count == 2:
        other = scores[1 - seat]
        outcome = "win" if local > other else "loss" if local < other else "draw"
    return dict(result=outcome, scores=scores, rank=1 + sum(score > local for score in scores))


async def relay(client, mid, engine, seat, count):
    reply = None
    misses = turns = 0
    elapsed = 0.0
    while True:
        try:
            request, final = client.poll(mid, reply)
        except TransportError:
            request = final = None
        # A lost reply may already have been accepted. Only poll for new data.
        reply = None
        if final is not None:
            return dict(**result(seat, count, final), turns=turns,
                        running="persistent" if engine.persistent else "normal" if turns else None,
                        average_ms=round(elapsed * 1000 / turns, 1) if turns else None)
        if request is None:
            misses += 1
            if misses >= 6:
                raise ValueError("未取得下一手或终局，请用已显示的对局 ID 核实赛果")
            await asyncio.sleep(1)
            continue
        misses = 0
        start = time.monotonic()
        reply = await engine.decide(request)
        elapsed += time.monotonic() - start
        turns += 1
        if turns == 1:
            mode = "常驻" if engine.persistent else "普通"
            print(f"本机首手已完成，{mode}运行", file=sys.stderr, flush=True)


async def run_match(client, name, path, protocol, seats, seat):
    try:
        mid = client.create(name, [p.get("version_id", "me") for p in seats])
    except Cooldown as wait:
        raise ValueError(f"平台限制开局频率，请至少等待 {wait.args[0]} 秒") from None
    except TransportError:
        raise ValueError("开局结果不确定，请先核对平台记录，勿重复开局") from None
    url = SITE + "/match/" + mid
    print(f"已创建对局 {url}，本机席位 {seat}", file=sys.stderr, flush=True)
    engine = Engine(path, name, protocol)
    try:
        summary = await relay(client, mid, engine, seat, len(seats))
    finally:
        await engine.close()
    return dict(game=name, match_id=mid, url=url, seat=seat, players=seats, protocol=protocol, **summary)


def play(game, engine, protocol, players):
    path = executable(engine)
    selected = select_game(game)
    seats = lineup(selected, players)
    identity, secret = play_credentials()
    account = identity["account_id"]
    print(f"对战账号 {account}，密钥来源 {identity['key_source']}", file=sys.stderr, flush=True)
    try:
        with closing(Client(account, secret)) as client:
            result = asyncio.run(run_match(client, selected["game"], path, protocol, seats, players.index("me")))
            return {**identity, **result}
    except KeyboardInterrupt:
        raise ValueError("已中断本机对战，请核对平台对局状态，勿自动重开") from None
