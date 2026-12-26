"""Validate the lineup and relay one match. Never retry a creation request."""

import asyncio
import json
import sys
import time
from contextlib import closing

from .. import SITE
from ..errors import Problem
from ..catalog import select_game
from ..versions import public_bot
from .auth import play_credentials
from .client import Client, RequestNotSent, TransportError
from .engine import Engine, executable

MAX_POLLS_WITHOUT_PROGRESS = 6


def lineup(game, players):
    if players.count("me") != 1 or len(players) < 2:
        raise ValueError("Specify exactly one me and at least one Bot ID.")
    low, high = game.get("min_players"), game.get("max_players")
    if not low or not high or low > high:
        raise ValueError("Could not verify the player count. No match was created.")
    if not low <= len(players) <= high:
        expected = str(low) if low == high else f"{low} to {high}"
        raise ValueError(f"{game['game']} requires {expected} players. Got {len(players)}.")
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
            raise ValueError(f"The Bot in seat {seat} is for a different game or its latest version is unavailable.")
        seats.append(dict(seat=seat, player=player, version=bot["version"], version_id=bot["version_id"]))
    return seats


def result(seat, count, final):
    reported_seat, scores = final
    if not scores:
        return dict(result="aborted", scores=[], rank=None)
    if reported_seat != seat or len(scores) != count:
        raise ValueError("The reported seat or player count differs from the initial lineup. Check the replay.")
    local = scores[seat]
    outcome = "finished"
    if count == 2:
        other = scores[1 - seat]
        outcome = "win" if local > other else "loss" if local < other else "draw"
    return dict(result=outcome, scores=scores, rank=1 + sum(score > local for score in scores))


def _same_request(previous, current):
    """Compare only while delivery is uncertain. Do not alter player input."""
    if previous == current:
        return True
    if previous.lstrip().startswith(("{", "[", '"')):
        try:
            return json.dumps(json.loads(previous), sort_keys=True) == json.dumps(json.loads(current), sort_keys=True)
        except (ValueError, RecursionError):
            pass
    return previous.split() == current.split()


async def _next_event(client, mid, previous, reply):
    """Submit one decision, then wait for a distinguishable request or a result."""
    uncertain = False
    for attempt in range(MAX_POLLS_WITHOUT_PROGRESS):
        # A signal received during synchronous HTTP must cancel before the next request.
        await asyncio.sleep(1 if attempt else 0)
        try:
            request, final = client.poll(mid, reply)
        except RequestNotSent:
            # No HTTP request was attempted. Keep the already computed reply.
            continue
        except TransportError:
            if reply is not None:
                uncertain = True
                reply = None
                print("Move delivery is unconfirmed. Pausing moves and checking the original match.",
                      file=sys.stderr, flush=True)
            continue

        reply = None
        if final is not None:
            return None, final
        if request is None or (uncertain and _same_request(previous, request)):
            continue
        return request, None

    if uncertain:
        raise ValueError("Could not confirm move delivery. Forwarding stopped. "
                         f"Check {SITE}/match/{mid} and do not restart automatically.")
    if reply is not None:
        raise ValueError(f"Connection failed. The last move was not sent. Check {SITE}/match/{mid}.")
    raise ValueError("No next turn or final result received. Check the result using the match ID shown earlier.")


async def relay(client, mid, engine, seat, count):
    request = reply = None
    turns = 0
    elapsed = 0.0
    while True:
        request, final = await _next_event(client, mid, request, reply)
        if final is not None:
            return dict(**result(seat, count, final), turns=turns,
                        running="persistent" if engine.persistent else "normal" if turns else None,
                        average_ms=round(elapsed * 1000 / turns, 1) if turns else None)
        await asyncio.sleep(0)
        start = time.monotonic()
        reply = await engine.decide(request)
        elapsed += time.monotonic() - start
        turns += 1
        if turns == 1:
            mode = "persistent" if engine.persistent else "normal"
            print(f"First local move complete. Running in {mode} mode.", file=sys.stderr, flush=True)


async def run_match(client, name, path, protocol, seats, seat):
    try:
        mid = client.create(name, [p.get("version_id", "me") for p in seats])
    except RequestNotSent:
        raise Problem("Connection failed. The match creation request was not sent.",
                      error_code="CONNECTION_FAILED", phase="create") from None
    except TransportError:
        raise Problem("Match creation is unconfirmed. Check your Botzone history. Do not start another match.",
                      error_code="WRITE_UNKNOWN",
                      phase="create", status="pending") from None
    url = SITE + "/match/" + mid
    print(f"Match created at {url}. Local seat {seat}.", file=sys.stderr, flush=True)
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
    print(f"Match account {account}. Key source {identity['key_source']}.", file=sys.stderr, flush=True)
    try:
        with closing(Client(account, secret)) as client:
            result = asyncio.run(run_match(client, selected["game"], path, protocol, seats, players.index("me")))
            return {**identity, **result}
    except KeyboardInterrupt:
        raise ValueError("Local match interrupted. Check the match on Botzone. Do not restart automatically.") from None
