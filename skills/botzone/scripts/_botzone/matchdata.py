"""Join public replay events with match metadata and save one JSON file per match."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import RateLimited, SITE
from .matchlist import public_table
from .replay import parse_replay, validate_log


def lookup(mid, reader, cache):
    # The public cursor is an exclusive upper bound. Trust only an exact ID in the result.
    if mid not in cache:
        upper = int(mid, 16) + 1
        before = f"{upper:024x}" if upper < 1 << 96 else None
        table, _ = public_table(reader, before)
        cache.clear()
        for row in table.rows:
            if cache.setdefault(row["match_id"], row) != row:
                cache.clear()
                raise ValueError("同一对局的公开记录不一致")
    return cache.get(mid)


def detail(mid, reader, cache=None):
    result = parse_replay(reader("/match/" + mid), mid)
    result.update(game=None, date=None, raw_status=None)
    for seat in result["players"]:
        seat["display_name"] = seat["name"]
    try:
        row = lookup(mid, reader, {} if cache is None else cache)
    except RateLimited:
        raise
    except (ValueError, OSError):
        row = None
    if row is None:
        return dict(result, warning="公开列表未能核实这局的比赛信息，仅返回公开回放数据。")
    result.update(game=row["game"], date=row["date"], raw_status=row["raw_status"])
    if len(row["players"]) != len(result["players"]):
        return dict(result, warning="公开列表与回放人数不符，未补充选手信息。")
    for seat, player in zip(result["players"], row["players"]):
        name = player["name"]
        if player["author"]:
            name = f'[{player["author"]}]{name}'
        if (name != seat["name"] or player["score"] is not None and seat["score"] is not None
                and player["score"] != seat["score"]):
            result["warning"] = "部分席位的名称或比分不一致，未补充这些席位的选手信息。"
            continue
        seat.update(name=player["name"], bot_id=player["bot_id"], author=player["author"] or None,
                    version=player["version"])
    return result


def encode_replay(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf8")


def save_new(path, data):
    # Publish a complete file without overwriting a concurrent download.
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(encode_replay(data))
        if os.name == "nt":
            os.rename(temp.name, path)
        else:
            os.link(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def validate_existing(path, mid):
    """Check the local replay without fetching, rewriting or trusting its filename alone."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("同名路径不是普通文件")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        # Python can decode non-finite numbers and lone surrogates that cannot be exported.
        encode_replay(data)
    except ValueError:
        raise ValueError("已有文件不是有效的 UTF-8 JSON") from None
    if not isinstance(data, dict) or data.get("match_id") != mid or data.get("source") != SITE + "/match/" + mid:
        raise ValueError("已有文件的对局 ID 或回放链接不符")
    if "warning" in data and not isinstance(data["warning"], str):
        raise ValueError("已有文件的警告字段格式错误")
    if data.get("status") != "finished":
        raise ValueError("已有文件缺少已完成状态")
    players = data.get("players")
    last = validate_log(data.get("log"), players)
    scores = last.get("content")
    for i, player in enumerate(players):
        if (type(player.get("seat")) is not int or player["seat"] != i
                or not isinstance(player.get("name"), str) or not player["name"].strip()):
            raise ValueError("已有文件的席位或玩家名称无效")
        if isinstance(scores, dict) and player.get("score") != scores.get(str(i)):
            raise ValueError("已有文件的比分与终局不符")
    return data


def download(directory, ids, reader):
    items = list(dict.fromkeys(ids))
    saved, skipped, failures, remaining, warnings = [], [], [], [], []
    cache = {}
    try:
        directory.mkdir(parents=True, exist_ok=True)
        # Use the physical volume for both paths when Windows redirects the profile.
        directory = directory.resolve(strict=True)
    except (OSError, ValueError, RuntimeError) as exc:
        failures = [dict(match_id=mid, stage="directory", reason=str(exc)) for mid in items]
    else:
        for i, mid in enumerate(items):
            path = directory / (mid + ".json")
            stage = "existing"
            try:
                if not path.is_symlink() and not path.exists():
                    stage = "download"
                    data = detail(mid, reader, cache)
                    stage = "save"
                    try:
                        save_new(path, data)
                    except FileExistsError:
                        # Another writer won the race. Check the winner before reporting a skip.
                        stage = "existing"
                if stage == "existing":
                    data = validate_existing(path, mid)
                    skipped.append(mid)
                else:
                    saved.append(mid)
                if "warning" in data:
                    warnings.append(dict(match_id=mid, reason=data["warning"]))
            except RateLimited as exc:
                failures.append(dict(match_id=mid, stage=stage, reason=str(exc)))
                remaining = items[i + 1:]
                break
            except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
                failures.append(dict(match_id=mid, stage=stage, reason=str(exc)))
    return dict(directory=str(directory), requested=len(items), duplicates=len(ids) - len(items),
                downloaded=len(saved), skipped=len(skipped), failed=len(failures), existing_check="local_structure",
                downloaded_ids=saved, skipped_ids=skipped, failures=failures, pending_ids=remaining, warnings=warnings)
