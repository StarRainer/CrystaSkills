"""Account file operations shared by standalone storage and versioned releases."""

import hashlib
import re
import secrets
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote

from .forms import mode, multipart, post, result
from . import object_id

CHUNK = 1024 * 1024


def arguments(sub):
    actions = sub.add_parser("storage", help="管理账号存储").add_subparsers(dest="operation", required=True)
    for operation in ("usage", "list", "verify", "download", "upload"):
        command = actions.add_parser(operation)
        command.add_argument("--author-id", type=object_id, required=True)
        if operation == "list":
            command.add_argument("--path", default="", help="相对存储根目录的路径，如 demo/v2")
        elif operation != "usage":
            command.add_argument("folder", type=Path, help="已打包目录")
        if operation == "upload":
            mode(command)
        if operation == "download":
            command.add_argument("--out", type=Path, required=True, help="新建独立回读目录")


class Listing(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.paths = set()
        self.links = {}
        self.deletable = set()
        self.complete = False
        self.link = None
        self.label = None
        self.sizes = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if (a.get("onclick") or "").startswith("Delete("):
            self.deletable.add(a.get("data-filename"))
        if tag == "input" and a.get("name") == "path":
            self.paths.add(a.get("value"))
        elif tag == "span":
            self.label = a.get("id")
            icons = (a.get("class") or "").split()
            if self.link and self.link != "/userfiles" and ("glyphicon-folder-open" in icons or "glyphicon-file" in icons):
                prefix = "/userfiles" + self.path + "/"
                link = unquote(self.link, errors="strict")
                if not link.startswith(prefix):
                    raise ValueError("存储条目与当前目录不符")
                name = link[len(prefix):]
                if not name or "/" in name or name in (".", "..") or name in self.links:
                    raise ValueError("无法识别存储目录条目")
                self.links[name] = "folder" if "glyphicon-folder-open" in icons else "file"
        elif tag == "a":
            self.link = a.get("href")

    def handle_data(self, data):
        if self.label in ("lblFolderSize", "lblMaxSize") and data.strip():
            if not data.strip().isdigit():
                raise ValueError("无法确定剩余空间")
            self.sizes[self.label] = int(data.strip())

    def handle_endtag(self, tag):
        if tag == "html":
            self.complete = True
        if tag == "span":
            self.label = None
        if tag == "a":
            self.link = None


def remote_path(path):
    if (not path.isprintable() or re.search(r'[\\?#%:"]', path)
            or any(not p or p in (".", "..") or p != p.strip() for p in path.split("/"))):
        raise ValueError("请给出相对存储根目录的路径，用 / 分隔，不含空段、相对跳转或网址参数")
    return path


def listing(client, path="", *, check_actions=False):
    if path:
        remote_path(path)
    suffix = "/" + path if path else ""
    parser = Listing(suffix)
    parser.feed(client.html("/userfiles" + quote(suffix)))
    parser.close()
    if parser.paths != {suffix} or len(parser.sizes) != 2:
        raise ValueError("不能确认存储目录或容量，请核实登录和页面结构")
    # A truncated listing could otherwise look like an empty directory.
    if check_actions and not parser.complete:
        raise ValueError("存储页面不完整，无法核对目录内容")
    if check_actions and parser.deletable != {suffix + "/" + name for name in parser.links}:
        raise ValueError("文件列表与管理页操作不一致，已停止")
    used, capacity = parser.sizes["lblFolderSize"], parser.sizes["lblMaxSize"]
    return dict(path=path, entries=parser.links, used=used, capacity=capacity, available_bytes=max(0, capacity - used))


def metadata(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def checked(raw, item):
    if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise ValueError("存储内容与清单不一致，禁止覆盖，请换用新资源版本目录")
    return raw


def file_bytes(client, path, limit, *, download=False):
    data, headers = client.fetch("/userfiles/" + quote(remote_path(path)), limit=limit)
    length = headers.get("Content-Length")
    if length is not None and int(length) != len(data):
        raise ValueError("存储文件下载不完整")
    # A first read without an expected digest must not accept a login page as a file.
    if (download and "text/html" in headers.get("Content-Type", "").lower()
            and "attachment" not in headers.get("Content-Disposition", "").lower()):
        raise ValueError("返回了网页，请核对文件路径和登录状态")
    return data


def fetch(client, item):
    path = item["path"].removeprefix("data/")
    return checked(file_bytes(client, path, item["bytes"]), item)


def readback(client, manifest, out=None):
    items = manifest.get("storage")
    if not items:
        raise ValueError("此提交包没有存储资源")
    files = [(Path(item["path"]).name, fetch(client, item)) for item in items]
    if out is not None:
        out.mkdir(parents=True, exist_ok=False)
        for name, data in files:
            with (out / name).open("xb") as f:
                f.write(data)
    return dict(downloads_match=True, download_status="complete", content_matches=True,
                files_verified=[name for name, _ in files])


def send_file(client, directory, name, data):
    """Match the site's Resumable.js settings, which coalesce a short tail."""
    chunks = max(1, len(data) // CHUNK)
    identifier = f"{len(data)}-{secrets.token_hex(16)}"
    for index in range(chunks):
        last = index + 1 == chunks
        block = data[index * CHUNK:None if last else (index + 1) * CHUNK]
        fields = dict(path="/" + directory if directory else "", filename=name, resumableChunkNumber=index + 1,
                      resumableChunkSize=CHUNK, resumableCurrentChunkSize=len(block),
                      resumableTotalSize=len(data), resumableType="application/octet-stream",
                      resumableIdentifier=identifier, resumableFilename=name,
                      resumableRelativePath=name, resumableTotalChunks=chunks)
        raw, _ = client.fetch("/userfile/uploadfile", **multipart(fields, "file", name, block))
        if last or raw.lstrip().startswith(b"{"):
            result(raw)


def directory_plan(client, directory):
    """Walk existing folders and record missing parents without creating them."""
    root = listing(client)
    entries = root["entries"]
    parent = ""
    create = []
    for name in remote_path(directory).split("/") if directory else ():
        child = (parent + "/" + name).lstrip("/")
        if name not in entries:
            create.append(child)
            entries = {}
        elif entries[name] == "folder":
            entries = listing(client, child)["entries"]
        else:
            raise ValueError("存储目录与已有文件冲突")
        parent = child
    return root, entries, create


def create_directories(client, paths):
    for path in paths:
        parent, _, name = path.rpartition("/")
        if name in listing(client, parent)["entries"]:
            raise ValueError("目录状态已变化，请重新预览")
        post(client, "/userfile/newfolder", dict(path="/" + parent if parent else "", name=name))


def upload_new(client, directory, name, data):
    current = listing(client, directory)
    if name in current["entries"]:
        raise ValueError("文件状态已变化，请重新预览")
    if len(data) > current["available_bytes"]:
        raise ValueError("存储空间不足，不会自动删除文件")
    send_file(client, directory, name, data)


def upload(client, folder, manifest, apply):
    items = manifest.get("storage")
    if not items:
        raise ValueError("此提交包没有存储资源")
    directory = items[0]["path"].removeprefix("data/").rpartition("/")[0]
    root, entries, create = directory_plan(client, directory)
    pending = {}
    for item in items:
        name = Path(item["path"]).name
        if name not in entries:
            pending[name] = checked((folder / item["path"]).read_bytes(), item)
        elif entries[name] == "file":
            fetch(client, item)
        else:
            raise ValueError("存储文件与已有目录冲突")
    needed = sum(map(len, pending.values()))
    if needed > root["available_bytes"]:
        raise ValueError("存储空间不足，不会自动删除文件")
    plan = dict(directory=directory, new_files=list(pending), bytes_required=needed, dry_run=not apply)
    if apply:
        create_directories(client, create)
        for name, data in pending.items():
            upload_new(client, directory, name, data)
        plan.update(readback(client, manifest))
    return plan
