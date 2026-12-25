"""Authenticated Botzone local AI protocol. No credentials in URLs outside this module."""

import getpass
import json
import math
import os
import re
import subprocess
import sys
import warnings
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urlsplit

from . import ID, SITE

MAX_READ = 1024 * 1024
MOVE = re.compile(r"[0-7](?: [0-7]){5}")
FIRST = "-1 -1 -1 -1 -1 -1"


class Cooldown(Exception):
    """The platform explicitly declined this attempt and supplied a delay."""


class TransportError(Exception):
    """Delivery is unknown. Treat creation and polling failures differently."""


def credential():
    secret = os.environ.pop("BOTZONE_LOCALAI_KEY", None)
    if not secret and sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                secret = getpass.getpass("Botzone 本地 AI 密钥（不回显） ")
            except (getpass.GetPassWarning, EOFError):
                raise ValueError("请使用可信终端或配置 BOTZONE_LOCALAI_KEY") from None
    if not secret or len(secret) > 10 or not secret.isprintable() or secret in (".", ".."):
        raise ValueError("请检查 BOTZONE_LOCALAI_KEY 或通过终端输入密钥")
    return secret


def header(value):
    if not isinstance(value, str) or not value or not value.isascii() or not value.isprintable():
        raise ValueError("接口请求头只能包含可打印的 ASCII 字符")
    return value


def parse_poll(message):
    """Parse new requests and terminal scores, including platform aborts."""
    lines = message.splitlines()
    if not lines or not re.fullmatch(r"[0-9]+ +[0-9]+", lines[0]):
        raise ValueError("本地 AI 响应无效，请核对账号与连接状态")
    requests, results = map(int, lines[0].split())
    if len(lines) != 1 + 2 * requests + results:
        raise ValueError("本地 AI 响应行数异常")
    moves, finals = {}, {}
    for i in range(requests):
        mid, move = lines[1 + 2 * i:3 + 2 * i]
        if not re.fullmatch(ID, mid) or mid in moves or not move.strip():
            raise ValueError("对局请求格式异常")
        moves[mid] = move
    for line in lines[1 + requests * 2:]:
        parts = line.split()
        if len(parts) < 3 or not re.fullmatch(ID, parts[0]) or parts[0] in finals:
            raise ValueError("对局结果格式异常")
        mid = parts[0]
        try:
            seat, count = map(int, parts[1:3])
            scores = list(map(float, parts[3:]))
        except ValueError:
            raise ValueError("比分格式异常") from None
        if len(scores) != count or (count and not 0 <= seat < count) or not all(map(math.isfinite, scores)):
            raise ValueError("比分或席位数量错误")
        finals[mid] = seat, scores
    return moves, finals


class Client:
    def __init__(self, account, secret):
        if not re.fullmatch(ID, account):
            raise ValueError("账号 ID 格式无效")
        self._prefix = "/api/" + account + "/" + quote(secret, safe="") + "/"
        self._conn = None

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    def _request(self, action, headers):
        # A fixed TLS origin and no redirect handler keep the path secret on errors.
        try:
            if self._conn is None:
                self._conn = HTTPSConnection(urlsplit(SITE).hostname, timeout=10)
            if self._conn.sock is None:
                self._conn.connect()
            self._conn.sock.settimeout(15 if action == "localai" else 55)
            self._conn.request("GET", self._prefix + action, headers={"Cache-Control": "no-cache", **headers})
            response = self._conn.getresponse()
            data = response.read(MAX_READ + 1)
            if response.will_close:
                self.close()
            if len(data) > MAX_READ:
                raise TransportError("响应过大")
            return response.status, data.decode("utf8").strip(), response.getheader("Retry-After")
        except (OSError, HTTPException, UnicodeError, ValueError):
            self.close()
            raise TransportError("Botzone 连接异常") from None

    def create(self, game, seat, copy_id):
        if not re.fullmatch(ID, copy_id) or seat not in (0, 1):
            raise ValueError("对手版本或席位无效")
        self.close()
        status, body, retry = self._request("runmatch", {
            "X-Game": header(game), f"X-Player-{seat}": "me", f"X-Player-{1-seat}": copy_id,
        })
        if status == 200 and re.fullmatch(ID, body):
            return body
        delay = re.search(r"wait (?:for )?(?:another )?([0-9]+) seconds?", body, re.I)
        if status in (403, 429) and (delay or (retry or "").isdigit()):
            raise Cooldown(max(1, int(delay[1]) if delay else 0, int(retry) if (retry or "").isdigit() else 0))
        if 400 <= status < 500 and status != 408:
            raise PermissionError(f"平台拒绝创建对局，HTTP {status}")
        raise TransportError("创建结果不确定")

    def poll(self, mid, reply=None):
        if not re.fullmatch(ID, mid):
            raise ValueError("对局 ID 无效")
        status, body, _ = self._request("localai", {} if reply is None else {"X-Match-" + mid: header(reply)})
        if status >= 500 or status == 408:
            raise TransportError("暂时无法拉取本地 AI 请求")
        if status != 200:
            raise ValueError(f"本地 AI 接口拒绝请求，HTTP {status}")
        moves, finals = parse_poll(body)
        return moves.get(mid), finals.get(mid)


def normalize(raw, protocol):
    if protocol == "amazons":
        if raw.lstrip().startswith("{"):
            obj = json.loads(raw)
            obj = obj.get("request", obj)
            if isinstance(obj, dict):
                obj = " ".join(str(obj[k]) for k in ("x0", "y0", "x1", "y1", "x2", "y2"))
            raw = obj
        raw = " ".join(raw.split())
        if raw != FIRST and not MOVE.fullmatch(raw):
            raise ValueError("Amazons 请求应为六个坐标")
    return raw


def engine_input(history, request, protocol):
    if protocol == "json":
        return json.dumps({"requests": [json.loads(r) for r, _ in history] + [json.loads(request)],
                           "responses": [json.loads(a) for _, a in history]}, ensure_ascii=True) + "\n"
    lines = [str(len(history) + 1)]
    for pair in history:
        lines.extend(pair)
    return "\n".join([*lines, request, ""])


def decide(engine, history, request, protocol, timeout_ms):
    # Never propagate the local AI secret or the browser session to a player.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("BOTZONE_")}
    data = engine_input(history, request, protocol).encode("utf8")
    try:
        result = subprocess.run([str(engine)], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, timeout=timeout_ms / 1000, check=True)
        text = result.stdout.decode("utf8").strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise ValueError("本地引擎执行失败或超时") from None
    if not text or len(text) > 8192:
        raise ValueError("引擎输出为空或过长")
    if protocol == "json":
        item = json.loads(text)
        if not isinstance(item, dict) or "response" not in item:
            raise ValueError("JSON 引擎缺少 response 字段")
        return header(json.dumps(item["response"], ensure_ascii=True, separators=(",", ":"), allow_nan=False))
    if protocol == "amazons" and not MOVE.fullmatch(text):
        raise ValueError("引擎必须输出一行六个坐标")
    return header(text)
