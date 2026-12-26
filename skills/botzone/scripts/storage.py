"""Work with individual Botzone account files without a project or release manifest."""

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import previews, run, storage, storage_ops, storage_state, writes
from _botzone.storage import metadata
from _botzone.errors import Problem, error_info
from _botzone.forms import Rejected
from _botzone.session import Session, Uncertain
from _botzone.writes import apply_option


def arguments():
    parser = argparse.ArgumentParser(description="管理 Botzone 账号存储。所有远端写入默认只预览。")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("usage", "查看容量和剩余空间"),
        ("list", "列出目录内容"),
        ("mkdir", "按需创建目录及其父目录"),
        ("upload", "上传本地文件到远端路径，回读校验"),
        ("download", "下载远端文件到新的本地文件"),
        ("verify", "比对本地与远端文件的大小和 SHA-256"),
        ("copy", "复制远端文件或目录到新路径"),
        ("move", "移动远端文件或目录到新路径"),
        ("rename", "在原目录内更名"),
        ("delete", "删除远端文件或目录，非空目录须先预览再确认"),
    ):
        cmd = commands.add_parser(action, help=help_text, description=help_text, allow_abbrev=False)
        if action == "list":
            cmd.add_argument("path", nargs="?", default="", help="省略时列出根目录")
        if action in ("upload", "verify"):
            cmd.add_argument("local", type=Path, help="本地文件")
        if action not in ("usage", "list"):
            cmd.add_argument("remote", type=storage.remote_path, help="相对存储根目录的路径")
        if action == "download":
            cmd.add_argument("out", type=Path, help="保存到此文件，不覆盖")
        elif action in ("move", "copy", "rename"):
            cmd.add_argument("target", type=storage.remote_path,
                             help="同级新名称" if action == "rename" else "完整目标路径，含新名称")
        elif action == "delete":
            cmd.add_argument("confirmation", nargs="?", help="非空目录预览返回的确认码")
        if action in ("mkdir", "upload", "move", "copy", "rename", "delete"):
            apply_option(cmd)
    args = parser.parse_args()
    if args.action == "delete" and args.confirmation and not args.apply:
        parser.error("确认码仅用于授权删除，请同时指定 --apply ACCOUNT_ID")
    return args


def matches(local, info):
    if local.stat().st_size != info["bytes"]:
        return False
    digest = hashlib.sha256()
    with local.open("rb") as stream:
        for chunk in iter(lambda: stream.read(storage.CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest() == info["sha256"]


def mkdir(client, remote, apply, slot):
    _, _, missing = storage.directory_plan(client, remote)
    slot.check(dict(remote=remote, new_directories=missing), apply)
    if apply and missing:
        storage.create_directories(client, missing)
        storage.listing(client, remote)
    return dict(remote=remote, new_directories=missing, dry_run=not apply)


def shared_parents(previous, current):
    """A sibling upload may have created a prefix of the approved parent directories."""
    missing = current["new_directories"]
    approved = previous.get("new_directories")
    return (isinstance(approved, list) and dict(previous, new_directories=missing) == current
            and (not missing or missing == approved[-len(missing):]))


def upload(client, local, remote, apply, account, record, slot):
    directory, _, name = remote.rpartition("/")
    root, entries, missing = storage.directory_plan(client, directory)
    if entries.get(name) == "folder":
        raise ValueError("上传目标是目录，请指定完整文件路径")
    if name in entries:
        info = metadata(storage.file_bytes(client, remote, root["capacity"]))
        if not matches(local, info):
            raise ValueError("远端同名文件内容不同，禁止覆盖")
        plan = dict(remote=remote, reused=True, new_directories=[], **info)
        slot.check(plan, apply)
        return dict(plan, bytes_required=0, uploaded=False, dry_run=not apply,
                    verified=True, verification="remote_sha256")

    size = local.stat().st_size
    if size > root["available_bytes"]:
        raise ValueError("存储空间不足，不会自动删除文件")
    with local.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("读取期间本地文件大小发生变化，请重新预览")
    info = metadata(data)
    plan = dict(remote=remote, reused=False, new_directories=missing, **info)
    slot.check(plan, apply, compatible=shared_parents)
    if apply:
        stage = "mkdir"
        try:
            storage.create_directories(client, missing)
            stage = "preflight"
            storage.check_destination(client, directory, name, size)
            journal = dict(action="upload", account_id=account, author_id=account, remote=remote, **info)
            stage = "record"
            writes.save_state(record, journal, True)
            stage = "upload"
            storage.send_file(client, directory, name, data)
            del data
            stage = "verify"
            if metadata(storage.file_bytes(client, remote, size)) != info:
                raise Problem("回读摘要不一致", error_code="UPLOAD_MISMATCH")
            record.unlink()
        except Rejected as exc:
            if stage == "upload":
                record.unlink()
            exc.details.update(action="upload", account_id=account, author_id=account, remote=remote,
                               **info, phase=stage, dry_run=False, uploaded=False, reused=False, verified=False,
                               verification="unverified")
            raise
        except (OSError, ValueError) as exc:
            if stage == "record":
                raise Problem("无法安全保存本机待核实记录，未发送文件，请检查用户环境和目录权限",
                              phase=stage, error_code="LOCAL_IO", dry_run=False, uploaded=False, reused=False,
                              verified=False, verification="unverified", **journal) from None
            if stage == "preflight":
                details = error_info(exc) if isinstance(exc, Problem) else {"error_code": "DESTINATION_CHANGED"}
                raise Problem("未发送文件，请检查目录和目标文件状态", phase=stage, action="upload", remote=remote,
                              account_id=account, author_id=account, dry_run=False, uploaded=False, reused=False,
                              verified=False, verification="unverified", **info, **details) from None
            raise Uncertain("上传或回读未核实，请先核对目录和文件摘要，勿重发",
                            action="upload", account_id=account, author_id=account, phase=stage,
                            remote=remote, **info, **error_info(exc), dry_run=False,
                            uploaded=False if stage == "mkdir" else None, reused=None, verified=False,
                            verification="unverified", next_command=["storage.py", "verify", str(local), remote]) from None
    return dict(plan, bytes_required=size, uploaded=apply, dry_run=not apply, verified=apply,
                verification="remote_sha256" if apply else "local_only")


def read_file(client, args):
    directory, _, name = args.remote.rpartition("/")
    listing = storage.listing(client, directory)
    if listing["entries"].get(name) != "file":
        raise ValueError("远端文件不存在或目标是目录")
    data = storage.file_bytes(client, args.remote, listing["capacity"], download=args.action == "download")
    info = metadata(data)
    if args.action == "verify":
        if not matches(args.local, info):
            raise ValueError("本地和远端文件的大小或 SHA-256 不一致")
        return dict(remote=args.remote, **info, verified=True, verification="remote_sha256")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as stream:
        stream.write(data)
    return dict(remote=args.remote, **info, out=str(args.out), verified=False, verification="download_digest")


def main():
    args = arguments()
    if args.action in ("upload", "verify") and (args.local.is_symlink() or not args.local.is_file()):
        raise ValueError("请指定普通本地文件，不能使用链接")
    if args.action == "download" and (args.out.exists() or args.out.is_symlink()):
        raise ValueError("下载目标已存在，请指定新文件")
    client = Session()
    author_id = getattr(args, "apply", None)
    apply = author_id is not None
    if not apply:
        author_id = client.identity()["account_id"]
    with storage_state.locked(client, args, author_id) as (record, plans):
        return execute(client, args, author_id, apply, record, plans)


def execute(client, args, author_id, apply, record, plans):
    if args.action in ("mkdir", "upload", "copy", "move", "rename", "delete"):
        source = previews.local_path(args.local) if args.action == "upload" else None
        slot = previews.Preview(record, author_id, args.action, args.remote, getattr(args, "target", None), source)
        if not apply:
            slot.begin()
    if args.action in ("usage", "list"):
        result = storage.listing(client, getattr(args, "path", ""))
        if args.action == "usage":
            result.pop("entries")
            result["pending_uploads"] = plans
    elif args.action == "mkdir":
        result = mkdir(client, args.remote, apply, slot)
    elif args.action == "upload":
        result = upload(client, args.local, args.remote, apply, author_id, record, slot)
    elif args.action in ("download", "verify"):
        result = read_file(client, args)
        if args.action == "verify":
            storage_state.complete(record, plans, result)
    elif args.action == "delete":
        result = storage_ops.delete(client, args.remote, slot, apply, args.confirmation)
    else:
        result = storage_ops.transfer(client, args.action, args.remote, args.target, apply, slot)
    result.setdefault("dry_run", False)
    if args.action in ("mkdir", "delete", "copy", "move", "rename"):
        result.setdefault("verified", apply)
        result["verification"] = ("tree" if apply else "plan")
    if args.action in ("usage", "list"):
        result["remote"] = result["path"]
    return dict(action=args.action, account_id=author_id, author_id=author_id, **result)


if __name__ == "__main__":
    sys.exit(run(main))
