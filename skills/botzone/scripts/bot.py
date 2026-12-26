"""Manage a Botzone bot, its versions and its source."""

import argparse
import difflib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import bot_changes, bots, object_id, publish, run, timestamp
from _botzone.catalog import key, select_game
from _botzone.downloads import save_new
from _botzone.versions import find_version


def text_source(raw):
    if b"\0" in raw:
        raise ValueError("Specify an output path for binary or compressed source. Files are not unpacked automatically.")
    return raw.decode("utf-8-sig")


def arguments():
    parser = argparse.ArgumentParser(description="Manage Bots and versions. Creation, publishing, edits and "
                                                 "deletion default to a preview.",
                                     allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="List your Bots or another account's public Bots", allow_abbrev=False)
    listing.add_argument("account", type=object_id, nargs="?", help="Omit to list your own Bots")
    listing.add_argument("--game", help="Filter by game")
    listing.add_argument("--name", help="Filter by Bot name")
    publish.arguments(sub)
    bot_changes.arguments(sub)
    actions = {"info": "Show the Bot settings and latest version", "versions": "List versions or inspect one version",
               "source": "Print or save the source for one version",
               "diff": "Compare source across two versions",
               "export": "Export source files for multiple versions"}
    for name, label in actions.items():
        p = sub.add_parser(name, help=label, allow_abbrev=False,
                           description=label + ("." if name == "info"
                                                else ". Specify a version number, version ID or latest."))
        p.add_argument("bot_id", type=object_id)
        if name in ("source", "diff", "export"):
            p.add_argument("--private", action="store_true",
                           help="Access private source only for your own Bot. Requires login.")
        if name == "versions":
            p.add_argument("version", nargs="?")
        if name == "source":
            p.add_argument("version")
        if name == "diff":
            p.add_argument("old")
            p.add_argument("new")
        if name in ("diff", "source"):
            p.add_argument("out", nargs="?", type=Path, help="Save to a new file (required with --private)")
        if name == "export":
            p.add_argument("directory", type=Path, help="Create a subdirectory here named after the Bot ID")
            p.add_argument("versions", nargs="+", help="One or more versions, or all for every version")

    args = parser.parse_args()
    if args.action in ("edit", "delete"):
        bot_changes.validate(args)
    if args.action in ("check", "repair"):
        publish.validate(args)
    if args.action in ("source", "diff") and args.private and not args.out:
        raise ValueError("With --private, specify a new local output file to keep private content out of logs.")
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
            meta["path"] = save_new(args.out, raw)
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
        result["path"] = save_new(args.out, delta.encode("utf8"))
    else:
        result.update(diff=delta[:30000], truncated=len(delta) > 30000)
    return result


def export_sources(info, args):
    items = info["versions"] if args.versions == ["all"] else [find_version(info, v) for v in args.versions]
    base = args.directory / args.bot_id
    if not info["open_source"] and not args.private:
        raise ValueError("This Bot's source is private. Use --private for a Bot you own.")
    base.mkdir(mode=0o700, parents=True)
    files = []
    for number, item in {item["version"]: item for item in items}.items():
        raw, meta = bots.download(info, item, args.private)
        path = base / f"v{number}.{meta['extension']}"
        meta["path"] = save_new(path, raw)
        files.append(meta)
        save_new(base / f"v{number}.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf8"))
    return {"bot_id": args.bot_id, "files": files}


if __name__ == "__main__":
    sys.exit(run(main))
