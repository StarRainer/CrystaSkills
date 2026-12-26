"""Offline transport contracts, including lost responses and privacy of diagnostics."""

import io
import json
import unittest
from contextlib import redirect_stderr
from urllib.error import HTTPError, URLError
from unittest.mock import patch

from test_botzone import BOT
from _botzone import RateLimited, forms, get, run, session
from _botzone.errors import Problem
from bot_site import Response


def error(status):
    return HTTPError("https://example.invalid", status, "private", {"Retry-After": "12"} if status == 429 else {}, io.BytesIO(b"secret"))


class Transport(unittest.TestCase):
    def setUp(self):
        for mock in (patch("time.sleep"), patch("urllib.request.OpenerDirector.open")):
            self.open = mock.start()
            self.addCleanup(mock.stop)

    def test_public_and_private_safe_reads_have_bounded_backoff(self):
        for read in (lambda: get("/mybots/detail/" + BOT), lambda: session.request("/mybots", cookie="offline=yes")):
            self.open.reset_mock()
            self.open.side_effect = [URLError("secret"), error(503), Response(b"ok")]
            self.assertEqual(read()[0], b"ok")
            self.assertEqual(self.open.call_count, 3)
            for cause, code in ((TimeoutError("private"), "READ_TIMEOUT"),
                                (ConnectionResetError("private"), "CONNECTION_FAILED"),
                                (error(502), "HTTP_ERROR")):
                self.open.reset_mock()
                self.open.side_effect = cause
                with self.assertRaises(Problem) as failed:
                    read()
                self.assertEqual(failed.exception.details["error_code"], code)
                self.assertEqual(self.open.call_count, 3)

    def test_no_retry_on_auth_limit_or_nontransient_error(self):
        for cause, kind, code in ((error(429), RateLimited, "RATE_LIMITED"),
                                  (error(403), session.AuthRequired, "AUTH_REQUIRED"),
                                  (error(404), Problem, "HTTP_ERROR")):
            self.open.reset_mock()
            self.open.side_effect = cause
            with self.assertRaises(kind) as failed:
                session.request("/mybots", cookie="offline=yes")
            self.assertEqual(failed.exception.details["error_code"], code)
            self.open.assert_called_once()

    def test_post_never_retries_even_for_transient_responses(self):
        for cause, code in ((TimeoutError("secret"), "READ_TIMEOUT"), (error(503), "HTTP_ERROR"),
                            (URLError("secret"), "CONNECTION_FAILED"), (error(429), "RATE_LIMITED")):
            self.open.reset_mock()
            self.open.side_effect = cause
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(run(lambda: session.request("/mybots/create", cookie="sid=private",
                                                             data=b"secret source")), 1)
            self.open.assert_called_once()
            result = json.loads(stderr.getvalue())
            self.assertEqual(result["phase"], "submit")
            self.assertEqual(result.get("cause_code", result["error_code"]), code)
            if code == "RATE_LIMITED":
                self.assertEqual(result["retry_after"], 12)
            else:
                self.assertEqual(result["error_code"], "WRITE_UNKNOWN")
            self.assertNotIn("private", stderr.getvalue())
            self.assertNotIn("secret", stderr.getvalue())

    def test_short_or_partial_data_cannot_prove_rejection_or_complete_a_backup(self):
        for header, value in (("Content-Length", "70"), ("Content-Length", "x"),
                              ("Content-Range", "bytes 0-5/19"), ("status", 206)):
            def response(*args, **kwargs):
                data = Response(b'{"success":false}')
                if header == "status":
                    data.status = value
                else:
                    data.headers[header] = value
                return data

            self.open.side_effect = response
            self.open.reset_mock()
            with self.assertRaises(session.Uncertain) as caught:
                session.request("/mybots/create", data=b"private")
            self.assertEqual(caught.exception.details["cause_code"], "INCOMPLETE_RESPONSE")
            self.open.assert_called_once()
            self.open.reset_mock()
            with self.assertRaises(Problem) as caught:
                get("/mybots/detail/" + BOT)
            self.assertEqual(caught.exception.details["attempts"], 3)

    def test_server_delay_takes_priority_and_malformed_redirect_is_private(self):
        for status in (429, 503):
            self.open.reset_mock()
            self.open.side_effect = err = error(status)
            err.headers["Retry-After"] = "Thu, 01 Jan 1970 00:01:30 GMT"
            with patch("time.time", return_value=0), self.assertRaises(Problem) as failed:
                session.request("/mybots")
            self.assertEqual(failed.exception.details["retry_after"], 90)
            self.open.assert_called_once()
        self.open.side_effect = ValueError("invalid URL SECRET")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(run(lambda: session.request("/mybots")), 1)
        self.assertNotIn("SECRET", stderr.getvalue())

    def test_explicit_rejection_is_distinct_and_redacted(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(run(lambda: forms.result(b'{"success":false,"message":"secret"}')), 1)
        self.assertNotIn("secret", stderr.getvalue())
        error_data = json.loads(stderr.getvalue())
        self.assertEqual((error_data["error_code"], error_data["status"]), ("REJECTED", "rejected"))
