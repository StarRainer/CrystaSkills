"""Compare optional acknowledgement evidence with the original write target."""

import re

from . import ID


def identifier(value):
    return value.get("_id") if isinstance(value, dict) else value


def conflict(state):
    """Report visibility conflicts before less specific contradictions."""
    if state.get("visibility_conflict"):
        return "VISIBILITY_CONFLICT", "Warning! The receipt shows public source code. Verify visibility immediately."
    if state.get("receipt_conflict"):
        return "TARGET_CONFLICT", "The platform receipt conflicts with the target. Check it manually."
    return None


def receipt(data, plan):
    """Keep only validated IDs and conflict flags. Missing evidence still requires a fresh read."""
    result = {}
    bot = data.get("bot", {})
    if not isinstance(bot, dict):
        result["receipt_conflict"] = True
        bot = {}

    def pin(key, value, expected):
        if (not isinstance(value, str) or not re.fullmatch(ID, value)
                or (expected and expected != value) or result.get(key, value) != value):
            result["receipt_conflict"] = True
        else:
            result[key] = value

    for row in (data, bot):
        for field in ("botid", "bot_id"):
            if field in row:
                pin("response_id", row[field], plan["bot_id"])
        if "version_id" in row:
            pin("version_id", row["version_id"], plan.get("version_id"))
        for key, expected in (("author_id", "account_id"), ("game_id", "game_id")):
            if key in row and row[key] != plan[expected]:
                result["receipt_conflict"] = True
    if "_id" in bot:
        pin("response_id", bot["_id"], plan["bot_id"])
    if ("user" in bot and identifier(bot["user"]) != plan["account_id"]
            or "game" in bot and identifier(bot["game"]) not in (plan["game_id"], plan["game"])
            or bot.get("name", plan["name"]) != plan["name"]
            or "language" in plan and bot.get("extension", plan["language"]) != plan["language"]):
        result["receipt_conflict"] = True
    visibility = plan.get("after", plan.get("settings", plan)).get("open_source")
    if visibility is False and bot.get("opensource") is True:
        result.update(visibility_conflict=True, receipt_conflict=True)
    if "versions" in bot:
        versions = bot["versions"]
        count = plan.get("version_count") or plan.get("expected_version", plan.get("version", 0)) + 1
        if not isinstance(versions, list) or len(versions) != count:
            result["receipt_conflict"] = True
            return result
        ids = [identifier(item) for item in versions]
        for index, item in enumerate(versions):
            if (not isinstance(ids[index], str) or not re.fullmatch(ID, ids[index])
                    or isinstance(item, dict) and item.get("ver", index) != index):
                result["receipt_conflict"] = True
                return result
        if (len(set(ids)) != count or ids != plan.get("version_ids", ids)
                or plan.get("base_version_id") and (count < 2 or ids[-2] != plan["base_version_id"])):
            result["receipt_conflict"] = True
        pin("version_id", ids[-1], plan.get("version_id"))
    return result
