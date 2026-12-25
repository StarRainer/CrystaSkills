"""Work with individual Botzone account files without a project or release manifest."""

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _botzone import object_id, run, storage
from _botzone.forms import mode
from _botzone.session import Session


def arguments():
    parser = argparse.ArgumentParser(description="直接管理 Botzone 账号存储。新建目录和上传默认只预览。")
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("usage", "查看容量和剩余空间"),
        ("list", "列出目录内容"),
        ("mkdir", "按需创建目录及其父目录"),
        ("upload", "上传单个文件并回读校验，不覆盖已有文件"),
        ("download", "下载单个文件到新的本地文件"),
        ("verify", "比对本地与远端文件的大小和 SHA-256"),
    ):
        cmd = commands.add_parser(action, help=help_text, allow_abbrev=False)
        cmd.add_argument("--author-id", required=True, type=object_id, help="预期的存储账号 ID")
        if action == "list":
            cmd.add_argument("--path", default="", help="相对存储根目录的路径，默认列出根目录")
        if action in ("upload", "verify"):
            cmd.add_argument("local", type=Path, help="本地文件")
            cmd.add_argument("--remote", required=True, type=storage.remote_path, help="含文件名的远端相对路径")
        if action in ("mkdir", "download"):
            cmd.add_argument("remote", type=storage.remote_path, help="远端相对路径")
        if action == "download":
            cmd.add_argument("--out", type=Path, required=True, help="保存到此文件，不覆盖")
        if action in ("upload", "mkdir"):
            mode(cmd)
    return parser.parse_args()


def metadata(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def matches(local, info):
    if local.stat().st_size != info["bytes"]:
        return False
    digest = hashlib.sha256()
    with local.open("rb") as stream:
        for chunk in iter(lambda: stream.read(storage.CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest() == info["sha256"]


def mkdir(client, remote, apply):
    _, _, missing = storage.directory_plan(client, remote)
    if apply and missing:
        storage.create_directories(client, missing)
        storage.listing(client, remote)
    return dict(remote=remote, new_directories=missing, dry_run=not apply)


def upload(client, local, remote, apply):
    directory, _, name = remote.rpartition("/")
    root, entries, missing = storage.directory_plan(client, directory)
    if entries.get(name) == "folder":
        raise ValueError("上传目标是目录，请指定完整文件路径")
    if name in entries:
        info = metadata(storage.file_bytes(client, remote, root["capacity"]))
        if not matches(local, info):
            raise ValueError("远端同名文件内容不同，禁止覆盖")
        return dict(remote=remote, **info, new_directories=[], bytes_required=0,
                    reused=True, dry_run=not apply, verified=True)

    size = local.stat().st_size
    if size > root["available_bytes"]:
        raise ValueError("存储空间不足，不会自动删除文件")
    with local.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("读取期间本地文件大小发生变化，请重新预览")
    info = metadata(data)
    if apply:
        storage.create_directories(client, missing)
        storage.upload_new(client, directory, name, data)
        del data
        if metadata(storage.file_bytes(client, remote, size)) != info:
            raise ValueError("上传后回读不一致，请核对远端状态，勿直接重试")
    return dict(remote=remote, **info, new_directories=missing, bytes_required=size,
                reused=False, dry_run=not apply, verified=apply)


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
        return dict(remote=args.remote, **info, verified=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as stream:
        stream.write(data)
    return dict(remote=args.remote, **info, out=str(args.out))


def main():
    args = arguments()
    if args.action in ("upload", "verify") and (args.local.is_symlink() or not args.local.is_file()):
        raise ValueError("请指定普通本地文件，不能使用链接")
    if args.action == "download" and (args.out.exists() or args.out.is_symlink()):
        raise ValueError("下载目标已存在，请指定新文件")
    client = Session()
    client.require(args.author_id)
    if args.action in ("usage", "list"):
        result = storage.listing(client, getattr(args, "path", ""))
        if args.action == "usage":
            result.pop("entries")
    elif args.action == "mkdir":
        result = mkdir(client, args.remote, args.apply)
    elif args.action == "upload":
        result = upload(client, args.local, args.remote, args.apply)
    else:
        result = read_file(client, args)
    return dict(action=args.action, author_id=args.author_id, **result)


if __name__ == "__main__":
    sys.exit(run(main))
