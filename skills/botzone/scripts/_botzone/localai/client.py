"""Authenticated Botzone local AI protocol. No credentials in URLs outside this module."""

import math
import re
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urlsplit

from .. import ID, SITE

MAX_READ = 1024 * 1024


class Cooldown(Exception):
    """The platform explicitly declined this attempt and supplied a delay."""


class TransportError(Exception):
    """Assume delivery is unknown unless failure clearly preceded the send."""


class RequestNotSent(TransportError):
    """The connection failed before the HTTP request was attempted."""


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
        started = False
        try:
            if self._conn is None:
                self._conn = HTTPSConnection(urlsplit(SITE).hostname, timeout=10)
            if self._conn.sock is None:
                self._conn.connect()
            self._conn.sock.settimeout(15 if action == "localai" else 55)
            # Once request() starts, even a write error may follow a partial send.
            started = True
            self._conn.request("GET", self._prefix + action, headers={"Cache-Control": "no-cache", **headers})
            response = self._conn.getresponse()
            data = response.read(MAX_READ + 1)
            if response.will_close or len(data) > MAX_READ:
                self.close()
            if len(data) > MAX_READ:
                raise TransportError("响应过大")
            return response.status, data.decode("utf8").strip(), response.getheader("Retry-After")
        except (OSError, HTTPException, UnicodeError, ValueError):
            self.close()
            if not started:
                raise RequestNotSent("连接未建立，请求尚未发送") from None
            raise TransportError("Botzone 连接异常") from None

    def create(self, game, players):
        if players.count("me") != 1 or len(players) < 2 or any(
                p != "me" and not re.fullmatch(ID, p) for p in players):
            raise ValueError("玩家列表无效")
        headers = {"X-Game": header(game)}
        headers.update({f"X-Player-{seat}": player for seat, player in enumerate(players)})
        self.close()
        status, body, retry = self._request("runmatch", headers)
        if status == 200 and re.fullmatch(ID, body):
            return body
        delay = re.search(r"wait (?:for )?(?:another )?([0-9]+) seconds?", body, re.I)
        if status in (403, 429) and (delay or (retry or "").isdigit()):
            raise Cooldown(max(1, int(delay[1]) if delay else 0, int(retry) if (retry or "").isdigit() else 0))
        if status in (401, 403):
            raise PermissionError("LocalAI 拒绝开局，请核对账号权限及密钥配置，勿自动重试")
        if 400 <= status < 500 and status != 408:
            raise PermissionError(f"平台拒绝创建对局，HTTP {status}")
        raise TransportError("创建结果不确定")

    def poll(self, mid, reply=None):
        if not re.fullmatch(ID, mid):
            raise ValueError("对局 ID 无效")
        status, body, _ = self._request("localai", {} if reply is None else {"X-Match-" + mid: header(reply)})
        if status in (401, 403):
            raise PermissionError("LocalAI 拒绝访问，请核对账号权限及密钥配置，保留现有对局")
        if status >= 500 or status == 408:
            raise TransportError("暂时无法拉取本地 AI 请求")
        if status != 200:
            raise ValueError(f"本地 AI 接口拒绝请求，HTTP {status}")
        moves, finals = parse_poll(body)
        return moves.get(mid), finals.get(mid)
