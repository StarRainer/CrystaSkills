"""Authenticated Botzone local AI protocol. No credentials in URLs outside this module."""

import math
import re
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urlsplit

from .. import ID, SITE
from ..errors import Problem
from ..transport import RateLimited, incomplete, retry_after

MAX_READ = 1024 * 1024


class TransportError(Exception):
    """Assume delivery is unknown unless failure clearly preceded the send."""


class RequestNotSent(TransportError):
    """The connection failed before the HTTP request was attempted."""


def header(value):
    if not isinstance(value, str) or not value or not value.isascii() or not value.isprintable():
        raise ValueError("Request headers must contain only printable ASCII characters.")
    return value


def parse_poll(message):
    """Parse new requests and terminal scores, including platform aborts."""
    lines = message.splitlines()
    if not lines or not re.fullmatch(r"[0-9]+ +[0-9]+", lines[0]):
        raise ValueError("Invalid LocalAI response. Check the account and connection.")
    requests, results = map(int, lines[0].split())
    if len(lines) != 1 + 2 * requests + results:
        raise ValueError("Unexpected number of lines in the LocalAI response.")
    moves, finals = {}, {}
    for i in range(requests):
        mid, move = lines[1 + 2 * i:3 + 2 * i]
        if not re.fullmatch(ID, mid) or mid in moves or not move.strip():
            raise ValueError("Invalid match request format.")
        moves[mid] = move
    for line in lines[1 + requests * 2:]:
        parts = line.split()
        if len(parts) < 3 or not re.fullmatch(ID, parts[0]) or parts[0] in finals:
            raise ValueError("Invalid match result format.")
        mid = parts[0]
        try:
            seat, count = map(int, parts[1:3])
            scores = list(map(float, parts[3:]))
        except ValueError:
            raise ValueError("Invalid score format.") from None
        if len(scores) != count or (count and not 0 <= seat < count) or not all(map(math.isfinite, scores)):
            raise ValueError("Invalid scores or seat count.")
        finals[mid] = seat, scores
    return moves, finals


def check_access(status, body, seconds, mid=None):
    """Respect server pauses before the relay considers another poll."""
    context = dict(http_status=status, phase="create" if mid is None else "poll")
    if mid is not None:
        context["match_id"] = mid
    if status in (403, 429):
        delay = re.search(r"wait (?:for )?(?:another )?([0-9]{1,10}) seconds?", body, re.I)
        if status == 429 or delay or seconds is not None:
            after = max(int(delay[1]), seconds or 0) if delay else seconds
            raise RateLimited("Botzone is rate limiting requests. Pause requests.", after=after, **context)
    if status in (401, 403):
        raise Problem("LocalAI access denied. Check account permissions and key settings. Do not retry automatically.",
                      error_code="LOCALAI_ACCESS_DENIED", next_command=["localai.py", "key", "check"], **context)
    if 400 <= status < 500 and status != 408:
        raise Problem(f"Botzone rejected the LocalAI request (HTTP {status}).", error_code="REJECTED", **context)
    if (status == 408 or status >= 500) and seconds is not None:
        raise Problem("Botzone is temporarily unavailable. Pause requests and check the original match later. "
                      "Do not start another match.",
                      error_code="WRITE_UNKNOWN" if mid is None else "HTTP_ERROR",
                      status="pending", retry_after=seconds, **context)


class Client:
    def __init__(self, account, secret):
        if not re.fullmatch(ID, account):
            raise ValueError("Invalid account ID format.")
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
            status = response.status
            try:
                data = response.read(MAX_READ + 1)
                if len(data) > MAX_READ or incomplete(response, data):
                    raise ValueError("The response is too large or incomplete.")
                body = data.decode("utf8").strip()
            except (OSError, HTTPException, ValueError):
                self.close()
                # A damaged error page cannot turn a known refusal into a retry.
                if not isinstance(status, int) or status < 400:
                    raise
                body = ""
            if response.will_close:
                self.close()
            return status, body, retry_after(response.headers)
        except (OSError, HTTPException, ValueError):
            self.close()
            if not started:
                raise RequestNotSent("Could not connect. The request was not sent.") from None
            raise TransportError("Botzone connection error.") from None

    def create(self, game, players):
        if players.count("me") != 1 or len(players) < 2 or any(
                p != "me" and not re.fullmatch(ID, p) for p in players):
            raise ValueError("Invalid player list.")
        headers = {"X-Game": header(game)}
        headers.update({f"X-Player-{seat}": player for seat, player in enumerate(players)})
        self.close()
        status, body, seconds = self._request("runmatch", headers)
        if status == 200 and re.fullmatch(ID, body):
            return body
        check_access(status, body, seconds)
        raise TransportError("Match creation is unconfirmed.")

    def poll(self, mid, reply=None):
        if not re.fullmatch(ID, mid):
            raise ValueError("Invalid match ID.")
        status, body, retry = self._request("localai", {} if reply is None else {"X-Match-" + mid: header(reply)})
        check_access(status, body, retry, mid)
        if status >= 500 or status == 408:
            raise TransportError("Could not fetch the next LocalAI request.")
        if status != 200:
            raise ValueError(f"The LocalAI endpoint rejected the request (HTTP {status}).")
        moves, finals = parse_poll(body)
        return moves.get(mid), finals.get(mid)
