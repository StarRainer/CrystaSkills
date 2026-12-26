"""Read Botzone's Bot management forms without executing page scripts."""

import re
from html.parser import HTMLParser

from . import ID
from .forms import BOT_SWITCHES, verify_switch


FIELDS = {
    "description": "description",
    "persistent": "persistent",
    "protocol": "simple_io",
    "visibility": "open_source",
}
SWITCH_VALUES = {
    "persistent": {"on": True, "off": False},
    "protocol": {"simple": True, "json": False},
    "visibility": {"public": True, "private": False},
}


def setting_value(field, text):
    if field == "description":
        value = text.strip()
        if not 1 <= len(value) <= 100 or "\0" in value:
            raise ValueError("简介应为 1 至 100 个字符")
        return value
    choices = SWITCH_VALUES[field]
    if text not in choices:
        raise ValueError(f"{field} 只能填 {' 或 '.join(choices)}")
    return choices[text]


def setting_argument(field, settings):
    value = settings[FIELDS[field]]
    if field == "description":
        return value
    for text, enabled in SWITCH_VALUES[field].items():
        if value is enabled:
            return text
    raise ValueError("原记录的设置值无效，请人工核对")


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


class CreateForm(FormParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.fields = set()
        self.switches = {}
        self.unavailable = set()
        self.games = {}
        self.compilers = set()
        self.select = self.option = None

    def handle_starttag(self, tag, attrs):
        a = self.attributes(tag, attrs)
        if tag == "form":
            self.active = a.get("id") == "frmCreateBot"
        if not self.active:
            return
        if tag in ("input", "select", "textarea"):
            name = a.get("name")
            self.fields.add(name)
            if name in {"id", "code", "game", "extension", "name", "description", "source"} and "disabled" in a:
                self.unavailable.add(name)
            if name in BOT_SWITCHES:
                if name in self.switches or tag != "input":
                    raise ValueError("创建表单开关异常")
                self.switches[name] = a
        if tag == "select":
            self.select = a.get("name")
        if tag == "option" and "disabled" not in a:
            value = a.get("value", "")
            if self.select == "game" and re.fullmatch(ID, value):
                self.option = (value, a.get("data-enable-simpleio") == "true")
            if self.select == "extension":
                self.compilers.add(value)

    def handle_data(self, text):
        if self.option and text.strip():
            self.games.setdefault(text.strip().casefold(), []).append(self.option)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "option":
            self.option = None
        if tag == "select":
            self.select = None
        if tag == "form":
            self.active = False


def matching(bots, game_id, name):
    return [b["bot_id"] for b in bots if b["game_id"] == game_id
            and b["name"].casefold() == name.casefold()]


class Controls(FormParser):
    """Check the same controls the management page would submit."""

    def __init__(self, html):
        super().__init__()
        self.edit = self.games = False
        self.items = []
        self.removable = set()
        self.listed = []
        self.fields = {}
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = self.attributes(tag, attrs)
        if tag == "form":
            self.edit = a.get("id") == "frmModifyBot"
        name = a.get("name")
        if a.get("id") == "games":
            self.games = True
        if tag == "li":
            self.items.append(([], []))
        if tag == "a" and a.get("data-botid"):
            self.listed.append(a["data-botid"])
            if self.items:
                self.items[-1][0].append(a["data-botid"])
        if self.items and tag == "a" and name == "btnRemoveBot":
            disabled = ("disabled" in a or a.get("aria-disabled") == "true"
                        or "disabled" in (a.get("class") or "").split())
            self.items[-1][1].append(not disabled)
        if self.edit and tag in ("input", "textarea") and name:
            if name in self.fields:
                raise ValueError("修改表单字段重复")
            self.fields[name] = (tag, a)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "li" and self.items:
            ids, buttons = self.items.pop()
            if len(ids) == 1 and buttons == [True]:
                self.removable.add(ids[0])
        if tag == "form":
            self.edit = False

    def verify_list(self, bots):
        if (not self.games or "botid" not in self.fields or self.items
                or sorted(self.listed) != sorted(b["bot_id"] for b in bots)):
            raise ValueError("无法确认本人 Bot 列表完整，禁止推断目标或删除结果")

    def verify_edit(self, html, game_id, simple):
        for name in ("botid", "description", *BOT_SWITCHES):
            tag, attrs = self.fields.get(name, (None, {}))
            if not tag or (name != "simpleio" and "disabled" in attrs):
                raise ValueError("修改表单不完整或已禁用")
            if name in BOT_SWITCHES:
                verify_switch(name, attrs if tag == "input" else {})
        if simple:
            # The modify checkbox starts disabled. The selected game's option enables it.
            form = CreateForm()
            form.feed(html)
            form.close()
            support = [enabled for rows in form.games.values() for game, enabled in rows if game == game_id]
            if support != [True]:
                raise ValueError("无法确认该游戏支持简单交互")
