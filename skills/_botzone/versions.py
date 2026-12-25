"""Shared version metadata and version selection."""

import re

from . import ID, SITE, timestamp


def parse_versions(bot_id, result):
    path = "/mybots/detail/" + bot_id
    bot = result.get("bot") or {}
    if not result.get("success") or bot.get("_id") != bot_id:
        raise ValueError("Bot 不存在、不可见或登录已失效")
    latest = bot.get("last_version_update_at")
    items = bot["versions"]
    versions = []
    for number, item in enumerate(items):
        if not re.fullmatch(ID, item["_id"]) or item.get("ver", number) != number:
            raise ValueError("版本 ID 或顺序异常")
        versions.append({
            "version": number, "version_id": item["_id"], "description": item.get("desc", ""),
            "disabled": item.get("disabled"), "extension": item.get("extension"),
            "updated_at": item.get("updated_at") or (latest if number == len(items) - 1 else None),
        })
    return {"bot_id": bot_id, "name": bot["name"], "author": bot["user"]["name"],
            "game_id": bot["game"]["_id"], "game": bot["game"].get("name"),
            "open_source": bot.get("opensource") is True, "latest_extension": bot.get("extension"),
            "versions": versions, "source": SITE + path, "fetched_at": timestamp()}


def find_version(info, query):
    rows = info["versions"]
    if query == "latest" and rows:
        return rows[-1]
    for item in rows:
        if query in (str(item["version"]), item["version_id"]):
            return item
    raise ValueError(f"未找到版本 {query!r}")
