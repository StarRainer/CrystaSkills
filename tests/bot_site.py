"""Synthetic owner, game and source fixtures. No network or user data."""

import io
import json
from email import policy
from email.message import Message
from email.parser import BytesParser
from html import escape
from urllib.parse import parse_qs, urlsplit

OWNER, GAME, BOT, VERSION, OTHER = (c * 24 for c in "12345")
SOURCE = b"fn main() {}\n"


class Response(io.BytesIO):
    def __init__(self, data, *, filename=None):
        if not isinstance(data, bytes):
            data = (data if isinstance(data, str) else json.dumps(data)).encode()
        super().__init__(data)
        self.headers = Message()
        if filename:
            self.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
            self.headers["Content-Type"] = "application/octet-stream"


class Site:
    def __init__(self):
        self.account = OWNER
        self.author = OWNER
        self.name = "Demo"
        self.game = GAME
        self.bot = BOT
        self.versions = []
        self.source = SOURCE
        self.description = "Ataxx"
        self.simple = self.running = self.public = self.ranked = self.deleted = False
        self.ignore_create = set()
        self.ignore_modify = set()
        self.timeout = set()
        self.replies = {}
        self.posts = []
        self.calls = []

    def listing(self):
        def flag(value):
            return str(value).lower()

        row = ""
        if self.versions and not self.deleted:
            row = f'''<li><a class="botlistitem" data-gameid="{self.game}" data-botid="{self.bot}"
                data-ext="rs" data-opensrc="{flag(self.public)}" data-simpleio="{flag(self.simple)}"
                data-enablekeeprunning="{flag(self.running)}"><h4>{escape(self.name)}</h4>
                <p class="botdesc">{escape(self.description)}</p>
                <p class="botversion"><span>{len(self.versions) - 1}</span></p></a>
                <a name="btnRemoveBot"></a></li>'''
        return f'''<a href="/user/{self.account}">owner</a><div id="games">{row}</div>
            <form id="frmCreateBot"><select name="game">
            <option value="{GAME}" data-enable-simpleio="true">Ataxx</option>
            <option value="{OTHER}" data-enable-simpleio="false">Other</option></select>
            <select name="extension"><option value="rs">Rust</option><option value="cpp17">C++</option></select>
            <input name="id"><input name="name"><input name="source"><input name="code">
            <input type="checkbox" name="simpleio" disabled><input type="checkbox" name="enable_keep_running">
            <input type="checkbox" name="opensource"><textarea name="description"></textarea></form>
            <form id="frmModifyBot"><input name="botid"><textarea name="description"></textarea>
            <input type="checkbox" name="simpleio" disabled><input type="checkbox" name="enable_keep_running">
            <input type="checkbox" name="opensource"></form>'''

    def detail(self):
        return dict(_id=self.bot, game=dict(_id=self.game, name="Ataxx"), user=dict(_id=self.author, name="owner"),
                    name=self.name, desc=self.description, extension="rs", opensource=self.public,
                    enable_keep_running=self.running, simpleio=self.simple, deleted=self.deleted,
                    ranked=self.ranked, score=1000, versions=[dict(_id=v, disabled=False) for v in self.versions])

    def switches(self, fields, ignore):
        for key, attr in (("simpleio", "simple"), ("enable_keep_running", "running"), ("opensource", "public")):
            if key not in ignore:
                setattr(self, attr, fields.get(key) == "true")

    def post(self, path, req):
        if path == "/mybots/create":
            part = ("Content-Type: " + req.get_header("Content-type") + "\r\n\r\n").encode()
            msg = BytesParser(policy=policy.default).parsebytes(part + req.data)
            fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode()
                      for p in msg.iter_parts()}
            self.source = fields.pop("source").encode()
            if not fields["id"]:
                self.name = fields["name"]
                self.game = fields["game"]
                self.deleted = False
                self.bot = BOT
                self.versions = []
                self.switches(fields, self.ignore_create)
            self.versions.append(VERSION if not self.versions else OTHER)
            self.description = fields["description"]
        else:
            fields = {key: value[0] for key, value in parse_qs(req.data.decode()).items()}
            assert fields["botid"] == self.bot
            if path == "/mybots/modify":
                self.switches(fields, self.ignore_modify)
                self.description = fields["description"]
            elif path == "/mybots/rankbot":
                self.ranked = not self.ranked
            elif path == "/mybots/delete":
                self.deleted = True
                self.ranked = False
            else:
                raise AssertionError(path)
        self.posts.append((path, fields))
        if path in self.timeout:
            raise TimeoutError()
        return Response(self.replies.get(path, dict(success=True, bot=self.detail())))

    def open(self, req, **kwargs):
        url = urlsplit(req.full_url)
        assert url.scheme == "https" and url.hostname == "www.botzone.org.cn"
        path = url.path
        self.calls.append((req.get_method(), path))
        if req.data is not None:
            assert req.get_header("Cookie") == "offline=demo"
            return self.post(path, req)
        if path == "/mybots":
            return Response(self.listing())
        if path == "/mybots/detail/" + self.bot:
            return Response(dict(success=True, bot=self.detail(), table=""))
        if path.startswith("/mybots/viewsrc/" + self.bot + "/"):
            assert req.get_header("Cookie") == "offline=demo"
            version = self.versions[int(path.split("/")[-1])]
            return Response(self.source, filename=version + ".rs")
        raise AssertionError(path)
