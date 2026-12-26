"""Shared public ranking queries."""

import re

from . import ID, SITE, RankingPage, timestamp
from .versions import public_bot
from .catalog import fetch, select_game

PAGE_SIZE = 30


def leaders(rows, first):
    entries = []
    for row in rows:
        if not (row.bot_id or row.copy_id or "version" in row.props):
            continue
        cells = row.cells
        if (len(cells) < 6 or row.props[1:3] != ["name", "author"]
                or row.props[5] != "version" or not cells[1] or not cells[2]
                or not re.fullmatch(ID, row.bot_id) or not row.copy_id
                or not re.fullmatch(r"-?\d+(?:\.\d+)?", cells[3])):
            raise ValueError("The leaderboard is missing columns or IDs. Stopped to avoid reporting incorrect results.")
        rank = int(cells[0])
        if rank != len(entries) + first:
            raise ValueError("Ranks are not consecutive. Check the original leaderboard.")
        entries.append({"rank": rank, "name": cells[1], "author": cells[2],
                        "score": float(cells[3]), "version": int(cells[5]),
                        "author_id": row.author_id, "description": cells[4],
                        "extension": row.extension, "open_source": row.open_source,
                        "bot_id": row.bot_id, "copy_id": row.copy_id})
    return entries


def board(game, start=1, end=10):
    limit = end - start + 1
    selected = select_game(game)
    path = "/game/ranklist/" + selected["game_id"]
    bots = []
    sources = []
    seen = set()
    page_number = (start - 1) // PAGE_SIZE
    while len(bots) < limit:
        url = path + (f"?page={page_number}" if page_number else "")
        rows = leaders(fetch(url), 1 + PAGE_SIZE * page_number)
        sources.append(SITE + url)
        for bot in rows:
            if bot["bot_id"] in seen:
                raise ValueError("Ranks changed between pages. Try again later.")
            seen.add(bot["bot_id"])
            if bot["rank"] >= start and len(bots) < limit:
                bots.append(bot)
        if len(rows) < PAGE_SIZE:
            break
        page_number += 1
    if not bots:
        raise ValueError("No rankings in this range. The board may be empty, the range out of bounds or the page "
                         "structure different.")
    return {**selected, "source": sources[0], "pages": sources, "start": start,
            "end": end, "requested": limit, "returned": len(bots), "fetched_at": timestamp(), "bots": bots}


def locate(info):
    """Use the exact public ID, then check the row again after pagination."""
    path = f"/game/ranklist/{info['game_id']}"
    target = info["bot_id"]
    url = path + "/" + target
    first = 1
    try:
        rows = fetch(url)
    except RankingPage as jump:
        number, = jump.args
        first += number * PAGE_SIZE
        url = path + f"?page={number}"
        rows = fetch(url)
    rows = leaders(rows, first)
    found = [item for item in rows if item["bot_id"] == target]
    if len(found) != 1 or found[0]["author_id"] != info["author_id"]:
        raise ValueError("Leaderboard pages changed or the owner does not match. Query again later.")
    return found[0], SITE + url


def status(bot_id):
    info = public_bot(bot_id, include_history=True)
    versions = info.pop("history")
    info.update(rank=None, ranked_version=None, ranked_version_id=None, rank_source=None)
    if info["ranked"]:
        row, source = locate(info)
        version = row["version"]
        if not 0 <= version < len(versions) or versions[version][0] != row["copy_id"]:
            raise ValueError("The version IDs in the leaderboard and version history conflict. Query again.")
        info.update(rank=row["rank"], score=row["score"], ranked_version=version,
                    ranked_version_id=row["copy_id"], rank_source=source)
    info["latest_on_ladder"] = info["ranked"] and info["ranked_version_id"] == info["version_id"]
    info["fetched_at"] = timestamp()
    return info
