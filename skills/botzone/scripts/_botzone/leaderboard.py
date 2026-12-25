"""Shared public ranking queries."""

import re

from . import ID, SITE, RankingPage, timestamp
from .versions import public_bot
from .catalog import fetch, games, select_game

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
            raise ValueError("榜单列或 ID 不完整，已停止读取以免误报。")
        rank = int(cells[0])
        if rank != len(entries) + first:
            raise ValueError("排名不连续，请核对原榜单。")
        entries.append({"rank": rank, "name": cells[1], "author": cells[2],
                        "score": float(cells[3]), "version": int(cells[5]),
                        "author_id": row.author_id, "description": cells[4],
                        "extension": row.extension, "open_source": row.open_source,
                        "bot_id": row.bot_id, "copy_id": row.copy_id})
    return entries


def query(game, limit, start=1, *, allow_empty=False):
    if game is None:
        return {"source": SITE + "/games", "games": games(fetch("/games"))}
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
                raise ValueError("跨页排名发生变化，请稍后重试")
            seen.add(bot["bot_id"])
            if bot["rank"] >= start and len(bots) < limit:
                bots.append(bot)
        if len(rows) < PAGE_SIZE:
            break
        page_number += 1
    if not bots and not allow_empty:
        raise ValueError("请求的范围没有排名记录，可能是空榜、超出排名范围或页面已变化")
    return {**selected, "source": sources[0], "pages": sources, "start": start,
            "requested": limit, "fetched_at": timestamp(), "bots": bots}


def locate(info, window=None):
    """Use the exact public ID, then check the row again after pagination."""
    path = f"/game/ranklist/{info['game_id']}"
    target = info["bot_id"]
    url = path + "/" + target
    first = 1
    last_pages = {}
    try:
        rows = fetch(url, last_pages=last_pages)
    except RankingPage as jump:
        number, = jump.args
        first += number * PAGE_SIZE
        url = path + f"?page={number}"
        rows = fetch(url, last_pages=last_pages)
    rows = leaders(rows, first)
    found = [item for item in rows if item["bot_id"] == target]
    if len(found) != 1 or found[0]["author_id"] != info["author_id"]:
        raise ValueError("榜单分页已变化或作者不一致，请稍后重新查询")
    if window is not None:
        index = (first - 1) // PAGE_SIZE
        last = last_pages.get(info["game_id"])
        if last is None and len(rows) < PAGE_SIZE:
            last = index
        window.update(index=index, last=last, rows=rows)
    return found[0], SITE + url


def status(bot_id, *, window=None):
    info = public_bot(bot_id)
    info.update(rank=None, ranked_version=None, ranked_version_id=None, rank_source=None)
    if info["ranked"]:
        row, source = locate(info, window)
        version = row["version"]
        if version == info["version"] and row["copy_id"] != info["version_id"]:
            raise ValueError("榜单与版本列表的复制 ID 冲突，请重新查询")
        info.update(rank=row["rank"], score=row["score"], ranked_version=version,
                    ranked_version_id=row["copy_id"], rank_source=source)
    info["fetched_at"] = timestamp()
    return info
