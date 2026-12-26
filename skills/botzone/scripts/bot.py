"""Manage a Botzone bot, its versions and its source."""

import argparse
import difflib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import bot_changes, bots, object_id, publish, run, timestamp
from _botzone.catalog import key, select_game
from _botzone.versions import find_version


def text_source(raw):
    if b"\0" in raw:
        raise ValueError("二进制或压缩源码请指定输出路径保存，不自动解包")
    return raw.decode("utf-8-sig")


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return str(path.resolve())


def arguments():
    parser = argparse.ArgumentParser(description="管理 Bot 和版本。创建、发版、修改及删除默认预览。", allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="我的 Bot，或指定账号的公开列表", allow_abbrev=False)
    listing.add_argument("account", type=object_id, nargs="?", help="省略时查询本人列表")
    listing.add_argument("--game", help="按游戏筛选")
    listing.add_argument("--name", help="按 Bot 名称筛选")
    publish.arguments(sub)
    bot_changes.arguments(sub)
    actions = {"info": "查看 Bot 设置和最新版", "versions": "查看版本列表或指定版本",
               "source": "显示或保存一版源码", "diff": "比较两版源码", "export": "批量导出源码"}
    for name, label in actions.items():
        p = sub.add_parser(name, help=label, allow_abbrev=False,
                           description=label + ("。" if name == "info" else "。版本可填数字版本号、复制 ID 或 latest。"))
        p.add_argument("bot_id", type=object_id)
        if name in ("source", "diff", "export"):
            p.add_argument("--private", action="store_true", help="仅查看本人闭源 Bot，需登录")
        if name == "versions":
            p.add_argument("version", nargs="?")
        if name == "source":
            p.add_argument("version")
        if name == "diff":
            p.add_argument("old")
            p.add_argument("new")
        if name in ("diff", "source"):
            p.add_argument("out", nargs="?", type=Path, help="保存到新文件，--private 时必填")
        if name == "export":
            p.add_argument("directory", type=Path, help="将在此处新建以 Bot ID 命名的目录")
            p.add_argument("versions", nargs="+", help="指定一版或多版，全部导出填 all")

    args = parser.parse_args()
    if args.action in ("edit", "delete"):
        bot_changes.validate(args)
    if args.action in ("check", "repair"):
        publish.validate(args)
    if args.action in ("source", "diff") and args.private and not args.out:
        raise ValueError("--private 需要指定新的本地输出文件，以免私有内容进入日志")
    return args


def main():
    args = arguments()
    if args.action in ("edit", "delete"):
        return bot_changes.execute(args)
    if args.action in ("check", "create", "publish", "repair", "pending"):
        return publish.execute(args)
    if args.action == "list":
        url, entries = bots.profile(args.account)
        if args.game:
            game = select_game(args.game)
            entries = [b for b in entries if b["game_id"] == game["game_id"]]
        if args.name:
            entries = [b for b in entries if key(b["name"]) == key(args.name)]
        return {"source": url, "fetched_at": timestamp(), "bots": entries}

    info = bots.details(args.bot_id, getattr(args, "private", False))
    if args.action == "info":
        latest = find_version(info, "latest")
        info.pop("versions")
        return dict(info, version=latest["version"], version_id=latest["version_id"], disabled=latest["disabled"])
    if args.action == "versions":
        if args.version is not None:
            info["versions"] = [find_version(info, args.version)]
        return info

    if args.action == "source":
        raw, meta = bots.download(info, find_version(info, args.version), args.private)
        if args.out:
            meta["path"] = save(args.out, raw)
        else:
            meta["code"] = text_source(raw)
        return {"bot_id": args.bot_id, **meta}
    if args.action == "diff":
        return compare_sources(info, args)
    return export_sources(info, args)


def compare_sources(info, args):
    old, a = bots.download(info, find_version(info, args.old), args.private)
    new, b = bots.download(info, find_version(info, args.new), args.private)
    lines = [text_source(data).splitlines() for data in (old, new)]
    delta = "\n".join(difflib.unified_diff(*lines, f"v{a['version']}", f"v{b['version']}", lineterm=""))
    result = {"bot_id": args.bot_id, "old": a, "new": b, "identical_bytes": old == new}
    if args.out:
        result["path"] = save(args.out, delta.encode("utf8"))
    else:
        result.update(diff=delta[:30000], truncated=len(delta) > 30000)
    return result


def export_sources(info, args):
    items = info["versions"] if args.versions == ["all"] else [find_version(info, v) for v in args.versions]
    base = args.directory / args.bot_id
    if not info["open_source"] and not args.private:
        raise ValueError("此 Bot 未公开源码。自己的 Bot 可使用 --private")
    base.mkdir(parents=True, exist_ok=False)
    files = []
    for number, item in {item["version"]: item for item in items}.items():
        raw, meta = bots.download(info, item, args.private)
        path = base / f"v{number}.{meta['extension']}"
        meta["path"] = save(path, raw)
        files.append(meta)
        save(base / f"v{number}.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf8"))
    return {"bot_id": args.bot_id, "files": files}


if __name__ == "__main__":
    sys.exit(run(main))
