"""Exercise LocalAI key management with isolated files and synthetic credentials."""

import getpass
import io
import json
import os
import unittest
from contextlib import ExitStack, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_botzone import cli, skill
from _botzone import localai_auth as keys, session

auth = skill("auth")
localai = skill("localai")
A, B = "a" * 24, "b" * 24
MARKER = "mockOnly"


class LocalAIKeys(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(TemporaryDirectory())).resolve()
        stack.enter_context(patch.object(session, "location", return_value=self.folder / "session"))
        stack.enter_context(patch.object(session, "request", side_effect=AssertionError("No network")))
        stack.enter_context(patch.dict(os.environ))
        for name in (keys.ENV_KEY, "BOTZONE_USER_ID", "BOTZONE_COOKIE"):
            os.environ.pop(name, None)
        stack.enter_context(patch.object(session, "interactive", return_value=True))
        self.prompt = stack.enter_context(patch("getpass.getpass", return_value=MARKER))

    def enable_storage(self):
        # Exercise the file lifecycle on CI. Windows uses the real DPAPI round trip.
        if not keys.CAN_SAVE:
            stack = ExitStack()
            self.addCleanup(stack.close)
            stack.enter_context(patch.object(keys, "CAN_SAVE", True))
            stack.enter_context(patch.object(session, "protect", side_effect=lambda data, decrypt=False: data[::-1]))

    def test_login_and_session_status_do_not_use_localai(self):
        with patch.dict(os.environ, BOTZONE_LOCALAI_KEY=MARKER), \
                patch("builtins.input", return_value="test@example.invalid"), \
                patch.object(auth, "login", return_value={"account_id": A}) as login, \
                patch.object(keys, "status", side_effect=AssertionError("Unexpected key lookup")):
            self.assertEqual(cli(auth, "login")["account_id"], A)
            login.assert_called_once_with("test@example.invalid", MARKER)
            self.prompt.assert_called_once_with("Botzone password: ")
            self.assertEqual(cli(auth, "status"), {"saved": False, "external": False, "authenticated": None})
            self.assertEqual(os.environ[keys.ENV_KEY], MARKER)
        self.assertFalse(list(self.folder.iterdir()))

    def test_invalid_key_commands_never_change_configuration(self):
        self.enable_storage()
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli(auth, "localai")
            for args in (("status", A), (A, B), ("clear", "bad-id")):
                with self.assertRaises(SystemExit):
                    cli(localai, "key", *args)
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_key_commands_never_require_an_engine_or_start_a_match(self):
        self.enable_storage()
        with patch.object(localai, "Client", side_effect=AssertionError("No match")), \
                patch.object(localai, "make_plan", side_effect=AssertionError("No engine")), \
                patch.object(session, "credentials", side_effect=AssertionError("No login")):
            cli(localai, "key", A)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A])
            cli(localai, "key", "clear", A)

    def test_status_and_explicit_setup_do_not_require_login_or_reveal_secrets(self):
        self.enable_storage()
        result = cli(localai, "key", A)
        self.assertTrue(result["saved"])
        self.assertIsNone(result["authenticated"])
        self.assertNotIn(MARKER, json.dumps(result))
        self.assertIn(A, self.prompt.call_args.args[0])
        self.assertNotIn(MARKER.encode(), keys.path_for(A).read_bytes())
        with patch.object(session, "protect", side_effect=AssertionError("Status decrypted the key")):
            status = cli(localai, "key", "status")
            self.assertNotIn("saved", status)
            self.assertEqual(status["saved_accounts"], [A])
            self.assertIsNone(status["authenticated"])
            self.assertNotIn(MARKER, json.dumps(status))
        self.assertEqual(keys.credential(A), MARKER)
        self.prompt.assert_called_once()

    def test_session_selects_account_and_clear_and_logout_are_independent(self):
        self.enable_storage()
        with self.assertRaisesRegex(ValueError, "ACCOUNT_ID"):
            cli(localai, "key")
        self.prompt.assert_not_called()
        session.save("sid=demo")
        with patch.object(session.Session, "identity", return_value={"account_id": A}):
            cli(localai, "key")
            self.prompt.return_value = "other"
            cli(localai, "key", B)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A, B])
            cli(localai, "key", "clear")
        self.assertEqual(session.credentials(), "sid=demo")
        self.assertFalse(keys.path_for(A).exists())
        cli(auth, "logout")
        self.assertEqual(keys.credential(B), "other")
        cli(localai, "key", "clear", B)
        self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [])

    def test_implicit_account_uses_existing_cookie_only_to_identify_the_user(self):
        self.enable_storage()
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), \
                patch.object(session.Session, "identity", return_value={"account_id": A}) as identify:
            self.assertEqual(cli(localai, "key")["account_id"], A)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A])
            identify.assert_called_once_with()
            self.assertEqual(os.environ["BOTZONE_COOKIE"], "sid=demo")

    def test_external_override_does_not_modify_stored_key(self):
        self.enable_storage()
        cli(localai, "key", A)
        with patch.dict(os.environ, BOTZONE_LOCALAI_KEY="external", BOTZONE_USER_ID=B):
            status = cli(localai, "key", "status")
            self.assertTrue(status["external"])
            self.assertEqual(status["external_account"], B)
            with self.assertRaisesRegex(ValueError, "BOTZONE_USER_ID"):
                keys.credential(A)
            with self.assertRaisesRegex(ValueError, "BOTZONE_LOCALAI_KEY"):
                cli(localai, "key", A)
            self.assertEqual(keys.credential(B), "external")
            self.assertNotIn(keys.ENV_KEY, os.environ)
        self.assertEqual(keys.credential(A), MARKER)
        with patch.dict(os.environ, BOTZONE_LOCALAI_KEY="override"):
            self.assertEqual(keys.credential(A), "override")
        self.assertEqual(keys.credential(A), MARKER)

    def test_invalid_or_cancelled_setup_preserves_previous_key(self):
        self.enable_storage()
        cli(localai, "key", A)
        for failure in (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            self.prompt.side_effect = failure
            with self.assertRaisesRegex(ValueError, "取消"):
                cli(localai, "key", A)
        self.prompt.side_effect = None
        for bad in ("", " ", ".", "..", "bad\nvalue", "12345678901"):
            self.prompt.return_value = bad
            with self.assertRaises(ValueError):
                cli(localai, "key", A)
        self.prompt.return_value = "different"
        with patch.object(os, "replace", side_effect=OSError("different")), self.assertRaises(ValueError) as err:
            cli(localai, "key", A)
        self.assertNotIn("different", str(err.exception))
        self.assertEqual(list(self.folder.iterdir()), [keys.path_for(A)])
        self.assertEqual(keys.credential(A), MARKER)

    def test_misplaced_or_damaged_key_never_falls_back(self):
        self.enable_storage()
        cli(localai, "key", A)
        for raw in (keys.path_for(A).read_bytes(), b"damaged"):
            keys.path_for(B).write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "localai.py key " + B) as err:
                keys.credential(B)
            self.assertNotIn(MARKER, str(err.exception))
        self.prompt.assert_called_once()

    def test_temporary_input_and_missing_key_never_persist(self):
        self.enable_storage()
        self.assertEqual(keys.credential(A), MARKER)
        self.assertFalse(keys.path_for(A).exists())
        with patch.object(session, "interactive", return_value=False):
            with self.assertRaisesRegex(ValueError, "LOCALAI_KEY_REQUIRED.*localai.py key " + B):
                keys.credential(B)
            with self.assertRaisesRegex(ValueError, "交互终端"):
                cli(localai, "key", A)
        self.prompt.assert_called_once()

    def test_no_plaintext_fallback_without_protected_storage(self):
        with patch.object(keys, "CAN_SAVE", False):
            self.assertFalse(cli(localai, "key", "status")["can_save"])
            with self.assertRaisesRegex(ValueError, "加密保存"):
                cli(localai, "key")
            self.assertEqual(keys.credential(A), MARKER)
            self.assertFalse(list(self.folder.iterdir()))

    def test_never_echo_unexpected_command_line_values(self):
        for args in [(MARKER,), ("--key=" + MARKER,), ("clear", A, MARKER)]:
            errors = io.StringIO()
            with redirect_stderr(errors), self.assertRaises(SystemExit):
                cli(localai, "key", *args)
            self.assertNotIn(MARKER, errors.getvalue())
        self.prompt.assert_not_called()
