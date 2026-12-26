"""Shared encoding for the site's file and account forms."""

import json
import re
import secrets
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlencode

from .session import Uncertain
from .errors import Problem


BOT_SWITCHES = {"simpleio": "simple_io", "enable_keep_running": "persistent", "opensource": "open_source"}


class FormParser(HTMLParser):
    """A disabled fieldset or option group also disables its descendants."""

    def __init__(self):
        super().__init__()
        self.groups = []

    def attributes(self, tag, attrs):
        fields = dict(attrs)
        if tag in ("fieldset", "optgroup"):
            self.groups.append("disabled" in fields)
        if any(self.groups):
            fields["disabled"] = fields["inherited_disabled"] = True
        return fields

    def handle_endtag(self, tag):
        if tag in ("fieldset", "optgroup") and self.groups:
            self.groups.pop()


def verify_switch(name, attrs):
    # bots.js enables simpleio dynamically for the selected game.
    if ((attrs.get("type") or "").lower() != "checkbox"
            or "inherited_disabled" in attrs or ("disabled" in attrs and name != "simpleio")):
        raise ValueError("A checkbox is missing, invalid or disabled. Check the form.")


def bot_switches(settings):
    """FormConfig sets the submitted value to true, regardless of the HTML value."""
    if any(type(settings[key]) is not bool for key in BOT_SWITCHES.values()):
        raise ValueError("Bot settings have not been verified.")
    return {name: "true" for name, key in BOT_SWITCHES.items() if settings[key]}


class Rejected(Problem):
    """The platform returned an explicit negative acknowledgement."""

    def __init__(self, message="Botzone explicitly rejected the operation."):
        super().__init__(message, error_code="REJECTED", status="rejected", phase="submit")


def multipart(fields, field, name, contents, *, content_type="application/octet-stream"):
    if content_type not in ("application/octet-stream", "image/png", "image/jpeg"):
        raise ValueError("Invalid file type.")
    if field != "file" and not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
        raise ValueError("Invalid filename.")
    if not name or not name.isprintable() or name in (".", "..") or re.search(r'["/\\]', name):
        raise ValueError("Invalid filename.")
    boundary = secrets.token_hex(24)
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
                  f'Content-Type: {content_type}\r\n\r\n').encode())
    parts.extend([contents, f"\r\n--{boundary}--\r\n".encode()])
    return {"data": b"".join(parts), "content_type": f"multipart/form-data; boundary={boundary}"}


def post(client, path, fields):
    return result(client.fetch(path, data=urlencode(fields).encode())[0])


def result(raw):
    """Discard error text and any additional HTML before reporting to the caller."""
    try:
        body = raw.decode("utf-8-sig").strip()
        if body.startswith("<"):
            wrapped = re.fullmatch(r"(?:<html>\s*<body>\s*)?<pre[^>]*>(.*?)</pre>(?:\s*</body>\s*</html>)?",
                                   body, re.S | re.I)
            if not wrapped:
                raise ValueError
            body = unescape(wrapped[1])
        data = json.loads(body)
        if not isinstance(data, dict) or type(data.get("success")) is not bool:
            raise ValueError
    except ValueError:
        raise Uncertain("Could not verify the response. Check the saved result before retrying.") from None
    if not data["success"]:
        raise Rejected("Botzone rejected the operation. Check permissions, target and content.")
    return data
