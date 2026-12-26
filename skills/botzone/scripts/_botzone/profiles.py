"""Query public profiles and submit only the account field that was previewed."""

import hashlib
import re
import time
import zlib
from html.parser import HTMLParser
from pathlib import Path

from . import SITE, forms, get, page, previews, session, writes
from .errors import error_info


class Person(HTMLParser):
    """Scope identity to the person card, excluding bots, groups and the navbar."""

    def __init__(self):
        super().__init__()
        self.depth = self.cards = 0
        self.links = []
        self.names = []
        self.images = []
        self.level = self.created = self.field = self.link = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif a.get("itemtype") in ("http://schema.org/Person", "https://schema.org/Person"):
                self.depth = 1
                self.cards += 1
        if not self.depth:
            return
        if tag == "img" and (a.get("src") or "").startswith("/avatar/"):
            self.images.append(a["src"])
        elif tag == "a":
            self.link = a.get("href")
        elif tag == "span" and a.get("itemprop") == "name":
            self.links.append(self.link)
            self.names.append("")
            self.field = "name"
        elif tag == "span" and "label" in (a.get("class") or "").split():
            self.field = "level"
        elif a.get("itemprop") == "birthDate":
            self.created = a.get("datetime")

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1
        if tag == "a":
            self.link = None
        if tag == "span":
            self.field = None

    def handle_data(self, data):
        if self.depth and self.field == "name":
            self.names[-1] += data
        if self.depth and self.field == "level" and (m := re.fullmatch(r"\s*(\d+)\s*级\s*", data)):
            self.level = int(m[1])


def info(account):
    path = "/account/" + account
    card = Person()
    card.feed(page(path))
    card.close()
    avatar = f"/avatar/{account}.png"
    if (card.cards != 1 or card.depth or card.links != [path] or not card.names[0].strip()
            or card.images not in ([avatar], [avatar + "?large=true"])):
        raise ValueError("Could not verify a unique account, nickname and avatar. Check the account ID and page structure.")
    return dict(account_id=account, nickname=card.names[0].strip(), avatar=SITE + card.images[0],
                level=card.level, created_at=card.created, source=SITE + path)


def image_size(data):
    """Check container structure and dimensions without decoding image pixels."""
    if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        pos = 8
        pixels = False
        while pos + 12 <= len(data):
            length = int.from_bytes(data[pos:pos + 4], "big")
            end = pos + 8 + length
            if end + 4 > len(data) or zlib.crc32(data[pos + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
                break
            kind = data[pos + 4:pos + 8]
            if kind == b"IEND":
                if length == 0 and end + 4 == len(data) and pixels:
                    return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
                break
            if kind == b"IDAT" and length:
                pixels = True
            pos = end + 4
    if data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        pos = 2
        frame = None
        while pos + 4 <= len(data) and data[pos] == 255:
            marker = data[pos + 1]
            if marker == 255:
                pos += 1
                continue
            size = int.from_bytes(data[pos + 2:pos + 4], "big")
            if size < 2 or pos + 2 + size > len(data):
                break
            if marker in (0xc0, 0xc1, 0xc2) and size >= 11:
                frame = ("jpg", int.from_bytes(data[pos + 7:pos + 9], "big"),
                         int.from_bytes(data[pos + 5:pos + 7], "big"))
            if marker == 0xda:
                if frame and size >= 8 and pos + 2 + size < len(data) - 2:
                    return frame
                break
            pos += size + 2
    raise ValueError("Provide a square PNG or JPEG image.")


def picture(value):
    path = Path(value)
    if not path.is_file():
        raise ValueError("Choose a local avatar file.")
    with path.open("rb") as file:
        data = file.read(12 * 1024**2 + 1)
    if len(data) > 12 * 1024**2:
        raise ValueError("The avatar exceeds the 12 MiB read limit.")
    ext, width, height = image_size(data)
    if not width or width != height:
        raise ValueError("Use a square avatar.")
    return dict(file=path.name, format=ext, width=width, height=height, bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest()), data


def avatar_hash(account):
    # Botzone caches avatar responses for a day, even though the URL stays constant.
    raw, _ = get(f"/avatar/{account}.png?large=true&v={time.time_ns()}")
    try:
        image_size(raw)
    except ValueError:
        raise ValueError("Could not verify the remote avatar. Check it manually.") from None
    return hashlib.sha256(raw).hexdigest()


def submit(client, plan, data):
    account = plan["account_id"]
    field, target = plan["field"], plan["after"]
    client.require(account)
    acknowledged = True
    failure = {}
    try:
        if field == "nickname":
            forms.post(client, "/config/changenick", {"nick": target})
        else:
            ext = target["format"]
            upload = forms.multipart({}, "avatar", "avatar." + ext, data,
                                     content_type="image/png" if ext == "png" else "image/jpeg")
            forms.result(client.fetch("/config/changeavatar", **upload)[0])
    except (session.Uncertain, OSError) as exc:
        # The request may have succeeded. Only read back, never resubmit.
        acknowledged = False
        failure = error_info(exc)

    receipt = dict(plan, dry_run=False, changed=True, acknowledged=acknowledged)
    try:
        if field == "nickname":
            if info(account)["nickname"] == target:
                return dict(receipt, nickname=target, verification="nickname")
        else:
            current = avatar_hash(account)
            if current == target["sha256"]:
                return dict(receipt, verification="exact_bytes", remote_sha256=current)
            # A changed image alone is insufficient evidence after a lost response.
            if acknowledged and current != plan["before"]:
                return dict(receipt, verification="avatar_changed", remote_sha256=current)
    except (ValueError, OSError) as exc:
        failure.update(error_info(exc))
    raise session.Uncertain(f"The update is unconfirmed. Run profile.py info {account} to check the profile and "
                            "avatar. Do not retry automatically.",
                            action="edit", account_id=account, phase="verify", acknowledged=acknowledged,
                            next_command=["profile.py", "info", account], **failure)


def edit(field, value, apply):
    data = None
    if field == "nickname":
        if not re.fullmatch(r"(?![0-9])[_A-Za-z0-9\u4e00-\u9fa5]{3,18}", value):
            raise ValueError("Use 3 to 18 Chinese characters, letters, digits or underscores. "
                             "A nickname cannot start with a digit.")
        target = value
    elif field == "avatar":
        target, data = picture(value)
    else:
        raise ValueError("Unsupported profile field.")
    client = session.Session()
    account = apply or client.identity()["account_id"]
    folder = session.account_directory("profile", account)
    path = folder / "preview"
    with writes.exclusive(folder):
        if apply and client.identity()["account_id"] != account:
            raise ValueError("The signed-in account does not match the target.")
        slot = previews.Preview(path, account, "profile", field, previews.local_path(value) if field == "avatar" else value)
        if apply:
            saved = slot.take()
        else:
            slot.begin(replace_all=True)
        profile = info(account)
        before = profile["nickname"] if field == "nickname" else avatar_hash(account)
        changed = before != (target if field == "nickname" else target["sha256"])
        plan = dict(account_id=account, nickname=profile["nickname"], avatar=profile["avatar"],
                    field=field, before=before, after=target, change_required=changed)
        if not apply:
            slot.save(plan)
            return dict(plan, dry_run=True)
        if saved != plan:
            raise ValueError("The profile or input has changed. Preview again.")
        if not changed:
            return dict(plan, dry_run=False, changed=False)
        previews.invalidate(path)
        return submit(client, plan, data)
