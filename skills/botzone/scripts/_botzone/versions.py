"""Shared version metadata and version selection."""

import json
import math
import re

from . import ID, SITE, page, timestamp


def parse_versions(bot_id, result):
    path = "/mybots/detail/" + bot_id
    bot = result.get("bot") or {}
    if result.get("success") is not True or bot.get("_id") != bot_id:
        raise ValueError("Bot not found, inaccessible or session expired.")
    if not isinstance(bot.get("desc", ""), str) or not isinstance(bot["name"], str):
        raise ValueError("Invalid Bot name or description format.")
    latest = bot.get("last_version_update_at")
    items = bot["versions"]
    versions = []
    seen = {bot_id}
    for number, item in enumerate(items):
        if (not re.fullmatch(ID, item["_id"]) or item.get("ver", number) != number
                or item["_id"] in seen):
            raise ValueError("Invalid version IDs or version order.")
        seen.add(item["_id"])
        versions.append({
            "version": number, "version_id": item["_id"], "description": item.get("desc", ""),
            "disabled": item.get("disabled"), "extension": item.get("extension"),
            "updated_at": item.get("updated_at") or (latest if number == len(items) - 1 else None),
        })
    return {"author_id": bot["user"].get("_id"), "description": bot.get("desc"),
            "ranked": bot.get("ranked"), "score": bot.get("score"), "deleted": bot.get("deleted"),
            "rankplaycount": bot.get("rankplaycount"), "realrankplaycount": bot.get("realrankplaycount"),
            "simple_io": bot.get("simpleio"), "persistent": bot.get("enable_keep_running"),
            "bot_id": bot_id, "name": bot["name"], "author": bot["user"]["name"],
            "game_id": bot["game"]["_id"], "game": bot["game"].get("name"),
            "open_source": bot.get("opensource") if type(bot.get("opensource")) is bool else None,
            "latest_extension": bot.get("extension"),
            "versions": versions, "source": SITE + path, "fetched_at": timestamp()}


def find_version(info, query):
    rows = info["versions"]
    if query == "latest" and rows:
        return rows[-1]
    for item in rows:
        if query in (str(item["version"]), item["version_id"]):
            return item
    raise ValueError(f"Version {query!r} not found.")


def public_bot(bot_id, *, include_history=False):
    """Only expose the fields explicitly selected by parse_versions."""
    if not re.fullmatch(ID, bot_id):
        raise ValueError("A full Bot ID is required.")
    info = parse_versions(bot_id, json.loads(page("/mybots/detail/" + bot_id)))
    if (info["deleted"] is not False or not info["versions"]
            or not re.fullmatch(ID, info["game_id"]) or not re.fullmatch(ID, info["author_id"] or "")
            or any(type(info[k]) is not bool for k in ("ranked", "simple_io", "persistent", "open_source"))
            or type(info["score"]) not in (int, float) or not math.isfinite(info["score"])):
        raise ValueError("The Bot metadata is incomplete or the Bot was deleted. Cannot verify online status.")
    if include_history:
        info["history"] = [(v["version_id"], v["disabled"]) for v in info["versions"]]
    latest = info.pop("versions")[-1]
    return dict(info, version=latest["version"], version_id=latest["version_id"], disabled=latest["disabled"])
