"""Account storage listing, upload and download primitives."""

import hashlib
import re
import secrets
from html.parser import HTMLParser
from urllib.parse import quote, unquote

from .forms import multipart, post, result

CHUNK = 1024 * 1024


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
                    raise ValueError("The storage entry does not belong to this directory.")
                name = link[len(prefix):]
                if not name or "/" in name or name in (".", "..") or name in self.links:
                    raise ValueError("Could not identify a storage entry.")
                self.links[name] = "folder" if "glyphicon-folder-open" in icons else "file"
        elif tag == "a":
            self.link = a.get("href")

    def handle_data(self, data):
        if self.label in ("lblFolderSize", "lblMaxSize") and data.strip():
            if not data.strip().isdigit():
                raise ValueError("Could not determine available space.")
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
        raise ValueError("Use a path relative to the storage root with / separators. "
                         "Avoid empty segments, dot segments and URL parameters.")
    return path


def listing(client, path="", *, check_actions=False):
    if path:
        remote_path(path)
    suffix = "/" + path if path else ""
    parser = Listing(suffix)
    parser.feed(client.html("/userfiles" + quote(suffix)))
    parser.close()
    if parser.paths != {suffix} or len(parser.sizes) != 2:
        raise ValueError("Could not verify the storage directory or capacity. Check your login and the page structure.")
    # A truncated listing could otherwise look like an empty directory.
    if check_actions and not parser.complete:
        raise ValueError("The storage page is incomplete. Could not verify directory contents.")
    if check_actions and parser.deletable != {suffix + "/" + name for name in parser.links}:
        raise ValueError("The file list and available management actions disagree. Stopped.")
    used, capacity = parser.sizes["lblFolderSize"], parser.sizes["lblMaxSize"]
    return dict(remote=path, entries=parser.links, used=used, capacity=capacity, available_bytes=max(0, capacity - used))


def metadata(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def file_bytes(client, path, limit, *, download=False):
    data, headers = client.fetch("/userfiles/" + quote(remote_path(path)), limit=limit)
    length = headers.get("Content-Length")
    if length is not None and int(length) != len(data):
        raise ValueError("Incomplete file download.")
    # A first read without an expected digest must not accept a login page as a file.
    if (download and "text/html" in headers.get("Content-Type", "").lower()
            and "attachment" not in headers.get("Content-Disposition", "").lower()):
        raise ValueError("Received a web page instead of a file. Check the path and your login.")
    return data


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
        if last or raw.strip():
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
            raise ValueError("A file already exists at the requested directory path.")
        parent = child
    return root, entries, create


def create_directories(client, paths):
    for path in paths:
        parent, _, name = path.rpartition("/")
        if name in listing(client, parent)["entries"]:
            raise ValueError("The directory state has changed. Preview again.")
        post(client, "/userfile/newfolder", dict(path="/" + parent if parent else "", name=name))


def check_destination(client, directory, name, size):
    current = listing(client, directory)
    if name in current["entries"]:
        raise ValueError("The file state has changed. Preview again.")
    if size > current["available_bytes"]:
        raise ValueError("Insufficient storage space. No files will be deleted automatically.")


def upload_new(client, directory, name, data):
    check_destination(client, directory, name, len(data))
    send_file(client, directory, name, data)
