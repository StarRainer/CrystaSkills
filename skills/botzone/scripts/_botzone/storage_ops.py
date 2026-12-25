"""Verified operations on account files and directory trees."""

import hashlib
import json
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
        raise ValueError("找不到指定的远端文件或目录")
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
        raise ValueError("文件内容已变化，已停止，请重新核对两端")
    return data


def remove_tree(client, root, tree, destination=None):
    # Never issue a directory delete while it still contains entries.
    for relative in sorted(tree, reverse=True):
        path = at(root, relative)
        item = tree[relative]
        if inspect(client, path)[0] != item["kind"]:
            raise ValueError("待删除项目的类型已变化，请重新预览")
        if item["kind"] == "file":
            checked_file(client, path, item)
            if destination:
                checked_file(client, at(destination, relative), item)
        elif storage.listing(client, path, check_actions=True)["entries"]:
            raise ValueError("目录仍有内容，已停止删除，请重新预览")
        post(client, "/userfile/delete/" + quote(path), {})
        parent, _, name = path.rpartition("/")
        if name in storage.listing(client, parent, check_actions=True)["entries"]:
            raise ValueError("未能确认删除结果，请查目录，勿直接重试")


def delete(client, remote, author_id, apply, confirmation):
    tree = snapshot(client, remote)
    plan = describe(remote, tree)
    recursive = len(tree) > 1
    if recursive or confirmation is not None:
        # Bind the separate confirmation to this account, path and complete file contents.
        body = json.dumps([author_id, plan], sort_keys=True, separators=(",", ":"))
        code = hashlib.sha256(body.encode()).hexdigest()[:24]
        if apply and (not recursive or confirmation != code):
            raise ValueError("未确认完整清单或清单已变化，请重新预览并单独确认")
        if not apply:
            plan["confirmation"] = code
    if apply:
        remove_tree(client, remote, tree)
    return dict(plan, dry_run=not apply, deleted=apply)


def transfer(client, action, source, target, apply):
    if action == "rename":
        if "/" in target:
            raise ValueError("重命名只需同级新名称，跨目录请用 move")
        target = at(source.rpartition("/")[0], target)
    if source == target or target.startswith(source + "/") or source.startswith(target + "/"):
        raise ValueError("源和目标不能相同或互相包含")
    directory, _, name = target.rpartition("/")
    root, entries, missing = storage.directory_plan(client, directory)
    if name in entries:
        raise ValueError("远端目标已存在，不覆盖或合并")
    tree = snapshot(client, source)
    plan = describe(source, tree)
    if plan["bytes"] > root["available_bytes"]:
        raise ValueError("存储空间不足，复制完成并核验前必须保留源文件")
    directories = missing + [at(target, key) for key in sorted(tree) if tree[key]["kind"] == "folder"]
    remove = action in ("move", "rename")
    plan.update(target=target, new_directories=directories, remove_source=remove, dry_run=not apply)
    if not apply:
        return plan

    storage.create_directories(client, directories)
    for key, item in tree.items():
        if item["kind"] == "file":
            parent, _, filename = at(target, key).rpartition("/")
            storage.upload_new(client, parent, filename, checked_file(client, at(source, key), item))
    if snapshot(client, target) != tree:
        raise ValueError("目标与预览清单不一致，已保留源，请核对两端")
    if remove:
        if snapshot(client, source) != tree:
            raise ValueError("复制期间源发生变化，已保留两份，请重新核对")
        remove_tree(client, source, tree, target)
    return dict(plan, verified=True, source_removed=remove)
