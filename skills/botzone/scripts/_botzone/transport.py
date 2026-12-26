"""Bounded retries for known read operations. No redirects or retries for writes."""

import math
import re
import time
from email.utils import parsedate_to_datetime
from http.client import HTTPException, IncompleteRead
from urllib.error import HTTPError, URLError

from .errors import Problem

PUBLIC_TIMEOUT = 20
ACCOUNT_TIMEOUT = 30
READ_DELAYS = (0.5, 1.0)
TRANSIENT = {408, 502, 503, 504}


class RateLimited(Problem):
    def __init__(self, message="平台已限流（HTTP 429），请暂停请求。", *, after=None, phase="read",
                 http_status=429, **details):
        if after is not None:
            message += f"请至少等待 {after} 秒。"
        super().__init__(message, error_code="RATE_LIMITED", phase=phase, retry_after=after,
                         http_status=http_status, **details)


def retry_after(headers):
    value = (headers.get("Retry-After") or "").strip() if headers else ""
    if re.fullmatch("[0-9]{1,10}", value):
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo:
            return max(0, math.ceil(date.timestamp() - time.time()))
    except (ValueError, OverflowError, OSError, TypeError):
        pass
    return None


def incomplete(response, raw):
    # read(n) may return short data on EOF without raising IncompleteRead.
    headers = response.headers
    if getattr(response, "status", None) == 206 or headers.get("Content-Range") is not None:
        return True
    value = headers.get("Content-Length")
    if value is None:
        return False
    if hasattr(headers, "get_all") and len(headers.get_all("Content-Length")) != 1:
        return True
    return not re.fullmatch(r"[0-9]{1,20}", value.strip()) or int(value) != len(raw)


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
                if incomplete(response, raw):
                    raise IncompleteRead(b"")
                return raw, response.headers
        except HTTPError as exc:
            exc.close()
            status = exc.code
            info["http_status"] = status
            after = retry_after(exc.headers)
            if after is not None:
                info["retry_after"] = after
            if status == 429:
                raise RateLimited(after=after, phase=phase) from None
            if private and (status in (401, 403) or (not write and 300 <= status < 400)):
                raise AuthRequired(phase=phase) from None
            if redirect and status == 302:
                redirect(exc.headers.get("Location", "") if exc.headers else "")
            code, message = "HTTP_ERROR", f"Botzone HTTP {status}"
            retry = status in TRANSIENT and after is None
        except Problem:
            raise
        except ValueError:
            # urllib may include a private redirect target in the exception message.
            code, message, retry = "INVALID_RESPONSE", "平台响应格式异常", False
        except IncompleteRead:
            code, message, retry = "INCOMPLETE_RESPONSE", "平台响应不完整", True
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
