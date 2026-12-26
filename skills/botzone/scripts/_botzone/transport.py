"""Bounded retries for known read operations. No redirects or retries for writes."""

import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError

from .errors import Problem

PUBLIC_TIMEOUT = 20
ACCOUNT_TIMEOUT = 30
READ_DELAYS = (0.5, 1.0)
TRANSIENT = {408, 502, 503, 504}


class RateLimited(Problem):
    def __init__(self, message="平台已限流（HTTP 429），请暂停请求。", *, after=None, phase="read"):
        if after is not None:
            message += f"请至少等待 {after} 秒。"
        super().__init__(message, error_code="RATE_LIMITED", phase=phase, retry_after=after, http_status=429)


def exchange(opener, request, *, timeout, limit, private=False, redirect=None):
    """Only called by the public query and account form clients, never Local AI."""
    from .session import AuthRequired, Uncertain
    write = request.data is not None
    phase = "submit" if write else "read"
    for attempt in range(len(READ_DELAYS) + 1):
        info = {}
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    if write:
                        raise Uncertain("响应过大，提交结果待核实。")
                    raise Problem("响应超出读取上限", error_code="RESPONSE_TOO_LARGE", phase=phase)
                return raw, response.headers
        except HTTPError as exc:
            exc.close()
            status = exc.code
            info["http_status"] = status
            if status == 429:
                value = exc.headers.get("Retry-After", "") if exc.headers else ""
                after = int(value) if re.fullmatch("[0-9]{1,8}", value) else None
                raise RateLimited(after=after, phase=phase) from None
            if private and (status in (401, 403) or (not write and 300 <= status < 400)):
                raise AuthRequired(phase=phase) from None
            if redirect and status == 302:
                redirect(exc.headers.get("Location", "") if exc.headers else "")
            code, message = "HTTP_ERROR", f"Botzone HTTP {status}"
            retry = status in TRANSIENT
        except (OSError, HTTPException) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            if isinstance(reason, TimeoutError):
                code, message = "READ_TIMEOUT", "等待 Botzone 响应超时"
            else:
                code, message = "CONNECTION_FAILED", "Botzone 连接失败或中断"
            retry = True
        if write:
            raise Uncertain(message + "，写入结果待核对，勿重发。", cause_code=code, **info)
        if not retry or attempt == len(READ_DELAYS):
            raise Problem(message, error_code=code, phase=phase, attempts=attempt + 1, **info)
        time.sleep(READ_DELAYS[attempt])
