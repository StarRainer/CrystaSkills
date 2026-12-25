"""Query a public Botzone ranking range."""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _botzone import ID, SITE, positive, run, timestamp
from _botzone.catalog import fetch, games, select_game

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


def query(game, limit, start=1):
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
    if not bots:
        raise ValueError("请求的范围没有排名记录，可能是空榜、超出排名范围或页面已变化")
    return {**selected, "source": sources[0], "pages": sources, "start": start,
            "requested": limit, "fetched_at": timestamp(), "bots": bots}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", nargs="?", help="游戏中文名、英文名或 ID")
    parser.add_argument("--list", action="store_true", help="列出全部游戏")
    parser.add_argument("--top", type=positive, default=10, help="返回数量")
    parser.add_argument("--start", type=positive, default=1, help="起始名次（含）")
    args = parser.parse_args()
    if args.list == (args.game is not None):
        parser.error("请指定游戏名或 --list，二选一")
    return query(args.game, args.top, args.start)


if __name__ == "__main__":
    sys.exit(run(main))
