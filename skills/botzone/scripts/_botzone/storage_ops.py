"""Verified operations on account files and directory trees."""

import secrets
from urllib.parse import quote

from . import storage
from .forms import post


def at(root, relative):
    return "/".join(part for part in (root, relative) if part)


def inspect(client, path):
    parent, _, name = path.rpartition("/")
    folder = storage.listing(client, parent, check_actions=True)
    kind = folder["entries"].get(name)
    if not kind:
        raise ValueError("Remote file or directory not found.")
    return kind, folder["capacity"]


def snapshot(client, root):
    """Use relative keys so that the source and its copy can be compared directly."""
    kind, capacity = inspect(client, root)
    tree = {}
    pending = [("", kind)]
    while pending:
        relative, kind = pending.pop()
        path = at(root, relative)
        item = {"kind": kind}
        if kind == "file":
            item.update(storage.metadata(storage.file_bytes(client, path, capacity, download=True)))
        else:
            children = storage.listing(client, path, check_actions=True)["entries"]
            for name, child in children.items():
                pending.append((at(relative, storage.remote_path(name)), child))
        tree[relative] = item
    return tree


def describe(root, tree):
    entries = [dict(path=at(root, key), **tree[key]) for key in sorted(tree)]
    return dict(remote=root, entries=entries, bytes=sum(item.get("bytes", 0) for item in entries))


def checked_file(client, path, expected):
    data = storage.file_bytes(client, path, expected["bytes"], download=True)
    if storage.metadata(data) != {k: expected[k] for k in ("bytes", "sha256")}:
        raise ValueError("File contents changed. Stopped. Recheck the source and destination.")
    return data


def remove_tree(client, root, tree, destination=None):
    # Never issue a directory delete while it still contains entries.
    for relative in sorted(tree, reverse=True):
        path = at(root, relative)
        item = tree[relative]
        if inspect(client, path)[0] != item["kind"]:
            raise ValueError("The type of the item to delete has changed. Preview again.")
        if item["kind"] == "file":
            checked_file(client, path, item)
            if destination:
                checked_file(client, at(destination, relative), item)
        elif storage.listing(client, path, check_actions=True)["entries"]:
            raise ValueError("The directory still contains items. Deletion stopped. Preview again.")
        post(client, "/userfile/delete/" + quote(path), {})
        parent, _, name = path.rpartition("/")
        if name in storage.listing(client, parent, check_actions=True)["entries"]:
            raise ValueError("Could not confirm deletion. Check the directory before retrying.")


def delete(client, remote, slot, apply, confirmation):
    tree = snapshot(client, remote)
    plan = describe(remote, tree)
    if len(tree) > 1 and not apply:
        plan["confirmation"] = secrets.token_hex(12)
    slot.check(plan, apply, confirmation)
    if apply:
        remove_tree(client, remote, tree)
    return dict(plan, dry_run=not apply, deleted=apply)


def transfer(client, action, source, target, apply, slot):
    if action == "rename":
        if "/" in target:
            raise ValueError("For rename, specify a new name in the same directory. Use move to change directories.")
        target = at(source.rpartition("/")[0], target)
    if source == target or target.startswith(source + "/") or source.startswith(target + "/"):
        raise ValueError("The source and destination must be different and neither may contain the other.")
    directory, _, name = target.rpartition("/")
    root, entries, missing = storage.directory_plan(client, directory)
    if name in entries:
        raise ValueError("The remote destination already exists. Cannot overwrite or merge.")
    tree = snapshot(client, source)
    plan = describe(source, tree)
    if plan["bytes"] > root["available_bytes"]:
        raise ValueError("Insufficient space. The source must remain until the copy is complete and verified.")
    directories = missing + [at(target, key) for key in sorted(tree) if tree[key]["kind"] == "folder"]
    remove = action in ("move", "rename")
    plan.update(target=target, new_directories=directories, remove_source=remove)
    slot.check(plan, apply)
    plan["dry_run"] = not apply
    if not apply:
        return plan

    storage.create_directories(client, directories)
    for key, item in tree.items():
        if item["kind"] == "file":
            parent, _, filename = at(target, key).rpartition("/")
            storage.upload_new(client, parent, filename, checked_file(client, at(source, key), item))
    if snapshot(client, target) != tree:
        raise ValueError("The destination differs from the preview. The source was kept. Check both paths.")
    if remove:
        if snapshot(client, source) != tree:
            raise ValueError("The source changed during copying. Both copies were kept. Check both paths.")
        remove_tree(client, source, tree, target)
    return dict(plan, verified=True, source_removed=remove)
