"""Exercise the authenticated client without accessing any account."""

import json
import os
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from cli_helpers import BOT, GAME, cli, isolated_profile, skill
from _botzone import RateLimited
from _botzone import session as s


auth = skill("auth")
ladder = skill("ladder")


class WindowsProfile(unittest.TestCase):
    def test_windows_marker_is_case_insensitive_and_windows_only(self):
        for system, value, expected in (("nt", "User/AppData/Local", False),
                                        ("nt", "User/#!SaNdBoX.123/Local", True),
                                        ("posix", "User/#!sandbox.123/Local", False)):
            with patch.object(s.os, "name", system), patch.dict(os.environ, LOCALAPPDATA=value):
                self.assertIs(s.profile_redirected(), expected)


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(isolated_profile(Path(tmp).resolve()))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("BOTZONE_COOKIE", None)

    def test_redirected_profile_diagnoses_without_prompt_or_request(self):
        with patch.object(s, "profile_redirected", return_value=True), \
                patch.object(s, "request", side_effect=AssertionError("offline only")), \
                patch.object(s, "read_secret", side_effect=AssertionError("unexpected secret read")), \
                patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertEqual(cli(auth, "status"), dict(saved=False, external=False, authenticated=None,
                                                       profile_redirected=True))
            s.location().write_bytes(b"synthetic")
            self.assertTrue(cli(auth, "status")["saved"])
            for cmd, args in [(auth, ("login",)), (auth, ("logout",)), (auth, ("whoami",)),
                              (ladder, ("opponents", "--game", "Amazons")), (ladder, ("challenge", BOT, "--reconcile"))]:
                with self.subTest(args=args), patch("sys.stderr", StringIO()) as err, patch("sys.stdout", StringIO()) as out:
                    self.assertEqual(cmd.run(lambda: cli(cmd, *args)), 1)
                    self.assertEqual(out.getvalue(), "")
                    data = json.loads(err.getvalue())
                    self.assertEqual(data["error_code"], "WINDOWS_PROFILE_REDIRECTED")
                    self.assertEqual(data["phase"], "environment")
                    self.assertIs(data["profile_redirected"], True)
                    self.assertIs(data["persistent_profile_required"], True)
                    self.assertNotIn("next_command", data)
                    self.assertNotIn(s.location().parent.name, err.getvalue())
            self.assertEqual(s.location().read_bytes(), b"synthetic")

    def test_external_session_cannot_replace_persistent_records(self):
        with patch.object(s, "profile_redirected", return_value=True), patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), \
                patch.object(s, "request", side_effect=AssertionError("offline only")):
            self.assertEqual(s.credentials(), "sid=demo")
            self.assertEqual(cli(auth, "status"), dict(saved=False, external=True, authenticated=None,
                                                       profile_redirected=True))
            for scope in ("bot", "ladder", "profile", "storage"):
                with self.assertRaises(s.Problem) as error:
                    s.account_directory(scope, BOT)
                self.assertEqual(error.exception.details["error_code"], "WINDOWS_PROFILE_REDIRECTED")
            for args in [("challenge", BOT, "highest"), ("join", BOT), ("leave", BOT, "--reconcile")]:
                with self.assertRaises(s.Problem) as error:
                    cli(ladder, *args)
                self.assertEqual(error.exception.details["error_code"], "WINDOWS_PROFILE_REDIRECTED")
            self.assertEqual(list(s.location().parent.iterdir()), [])
            with patch.object(ladder.leaderboard, "board", return_value={"game": "Amazons"}):
                self.assertEqual(cli(ladder, "board", "Amazons"), {"game": "Amazons"})

    def test_store_priority_and_local_logout(self):
        self.assertEqual(cli(auth, "status"), dict(saved=False, external=False, authenticated=None,
                                                   profile_redirected=False))
        with self.assertRaises(s.AuthRequired):
            s.credentials()
        s.save("sid=demo")
        self.assertEqual(s.credentials(), "sid=demo")
        if os.name == "nt":
            self.assertNotIn(b"sid=demo", s.location().read_bytes())
        else:
            self.assertEqual(s.location().stat().st_mode & 0o077, 0)
        self.assertNotIn("demo", json.dumps(cli(auth, "status")))
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=external"):
            self.assertEqual(s.credentials(), "sid=external")
            self.assertTrue(cli(auth, "logout")["external"])
        self.assertFalse(s.location().exists())

    def test_account_operations_before_login_create_private_state(self):
        root = s.location().parent / "个人 目录" / "crystaskills"
        with patch.object(s, "location", return_value=root / "session"):
            previous = os.umask(0o002)
            try:
                folder = s.account_directory("bot", BOT)
                s.save("sid=demo")
            finally:
                os.umask(previous)
            self.assertEqual(s.credentials(), "sid=demo")
            if os.name == "posix":
                for directory in (root, folder.parent, folder):
                    self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                root.chmod(0o775)
                with self.assertRaises(ValueError):
                    s.save("sid=replaced")
                root.chmod(0o700)
                self.assertEqual(s.credentials(), "sid=demo")

    def test_reject_special_or_oversized_session_files(self):
        path = s.location()
        path.write_bytes(b"sid=" + b"x" * 70000)
        with self.assertRaises(s.AuthRequired):
            s.credentials()
        if os.name == "posix":
            s.save("sid=private")
            path.chmod(0o644)
            with self.assertRaises(s.AuthRequired):
                s.credentials()
            path.chmod(0o600)
            with patch("os.geteuid", return_value=path.stat().st_uid + 1), self.assertRaises(s.AuthRequired):
                s.credentials()
            target = path.rename(path.with_suffix(".original"))
            path.symlink_to(target)
            with self.assertRaises(s.AuthRequired):
                s.credentials()
            path.unlink()
            os.mkfifo(path, 0o600)
            with self.assertRaises(s.AuthRequired):
                s.credentials()

    def test_null_device_is_not_a_credential_terminal(self):
        with open(os.devnull) as null, patch("sys.stdin", null):
            self.assertFalse(s.interactive())

    def test_login_requires_interactive_input(self):
        with patch("sys.stdin.isatty", return_value=False), patch.object(s, "request") as http:
            with self.assertRaises(ValueError):
                cli(auth, "login")
            http.assert_not_called()

    def test_rejected_login_preserves_saved_session(self):
        s.save("sid=original")
        with patch.object(s, "request", return_value=(b'{"success":false}', {})) as http:
            with self.assertRaises(s.AuthRequired):
                s.login("a@example.invalid", "demo")
            self.assertEqual(http.call_count, 1)
        self.assertEqual(s.credentials(), "sid=original")

    def test_session_is_bound_to_one_origin(self):
        with patch.object(s, "build_opener") as opener:
            for path in ["//bad", "https://bad", "/x\\bad", "/x\nbad", "/x#bad"]:
                with self.assertRaises(ValueError):
                    s.request(path, cookie="sid=private")
            with self.assertRaises(s.AuthRequired):
                s.Session("cookie=bad\r\nLocation: bad")
            opener.assert_not_called()
            for code, expected in [(302, s.AuthRequired), (403, s.AuthRequired), (429, RateLimited)]:
                error = HTTPError("https://example.invalid", code, "private", {}, BytesIO(b"private"))
                opener.return_value.open.side_effect = error
                with self.assertRaises(expected) as caught:
                    s.request("/mybots", cookie="sid=private")
                self.assertNotIn("private", str(caught.exception))
            opener.return_value.open.side_effect = TimeoutError("sensitive body")
            with self.assertRaises(s.Uncertain):
                s.request("/login", data=b"demo")

    def test_inventory_ignores_only_the_empty_template(self):
        from _botzone.bots import inventory
        template = '<a href="#" class="botlistitem"><h4></h4></a>'
        item = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Demo</h4></a>'
        self.assertEqual(inventory(template + item)[0]["bot_id"], BOT)
        with self.assertRaises(ValueError):
            inventory(item.replace(BOT, ""))

    def test_require_bound_account(self):
        client = s.Session("sid=demo")
        html = f'<div id="games"></div><a href="/user/{GAME}">account</a>'
        with patch.object(client, "html", return_value=html):
            self.assertEqual(client.require(GAME), html)
            with self.assertRaises(ValueError):
                client.require(BOT)
        with self.assertRaises(s.AuthRequired):
            client.identity('<form id="frmLogin"></form>')
