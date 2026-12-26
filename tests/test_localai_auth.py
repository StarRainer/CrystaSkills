"""Exercise LocalAI key management with isolated files and synthetic credentials."""

import getpass
import io
import json
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cli_helpers import cli, isolated_profile, skill
from _botzone import session
from _botzone.localai import auth as keys, client, play

auth = skill("auth")
localai = skill("localai")
A, B = "a" * 24, "b" * 24
MARKER = "mockOnly"


class LocalAIKeys(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(TemporaryDirectory())).resolve()
        stack.enter_context(isolated_profile(self.folder))
        stack.enter_context(patch.object(session, "request", side_effect=AssertionError("No network")))
        stack.enter_context(patch.dict(os.environ))
        for name in (keys.ENV_KEY, "BOTZONE_USER_ID", "BOTZONE_COOKIE"):
            os.environ.pop(name, None)
        stack.enter_context(patch.object(session, "interactive", return_value=True))
        self.prompt = stack.enter_context(patch("getpass.getpass", return_value=MARKER))

    def page(self, href=None):
        if href is None:
            href = f"/api/{A}/{MARKER}/localai"
        return (f'<div id="games"><a href="/user/{A}">Profile</a></div>'
                f'<form id="frmLocalAIConfig"><a id="aConnectURL_localai" href="{href}">AI</a></form>')

    def test_online_check_only_reads_the_verified_page(self):
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), \
                patch.object(session, "request", return_value=(self.page().encode(), {})) as get, \
                patch.object(client.Client, "_request", side_effect=AssertionError("Unexpected API call")):
            result = cli(localai, "key", "check")
            self.assertEqual(result, dict(account_id=A, login_account=A, key_source="online",
                                          available=True, authenticated=None))
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [])
            get.assert_called_once_with("/mybots", cookie="sid=demo")
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_auto_lookup_reuses_identity_request_without_protected_storage(self):
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), patch.object(keys, "CAN_SAVE", False), \
                patch.object(session, "interactive", return_value=False), \
                patch.object(session, "request", return_value=(self.page().encode(), {})) as get:
            info, secret = keys.play_credentials()
            self.assertEqual(info, dict(account_id=A, login_account=A, key_source="online"))
            self.assertEqual(secret, MARKER)
            get.assert_called_once_with("/mybots", cookie="sid=demo")
            self.assertNotIn(keys.ENV_KEY, os.environ)
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_explicit_account_decodes_an_official_link_once(self):
        page = self.page(f"https://www.botzone.org.cn/api/{A}/a%2Bb%2521/localai")
        with patch.dict(os.environ, BOTZONE_USER_ID=A, BOTZONE_COOKIE="sid=demo"), \
                patch.object(session, "request", return_value=(page.encode(), {})) as get:
            self.assertEqual(keys.play_credentials()[1], "a+b%21")
            get.assert_called_once_with("/mybots", cookie="sid=demo")
        self.prompt.assert_not_called()

    def test_check_does_not_override_existing_sources(self):
        cli(localai, "key", A)
        page = self.page(f"/api/{A}/remote/localai")
        with patch.dict(os.environ, BOTZONE_USER_ID=A, BOTZONE_COOKIE="sid=demo", BOTZONE_LOCALAI_KEY="override"), \
                patch.object(session, "request", return_value=(page.encode(), {})) as get:
            info = cli(localai, "key", "check")
            self.assertTrue(info["available"])
            self.assertEqual(info["key_source"], "environment")
            self.assertEqual(keys.play_credentials(),
                             (dict(account_id=A, login_account=A, key_source="environment"), "override"))
            self.assertEqual(keys.play_credentials(),
                             (dict(account_id=A, login_account=A, key_source="saved"), MARKER))
            self.assertEqual(get.call_count, 3)
            get.assert_called_with("/mybots", cookie="sid=demo")
        self.prompt.assert_called_once()

    def test_no_login_or_expired_login_gives_guidance(self):
        for action in (keys.play_credentials, keys.check):
            with self.assertRaisesRegex(ValueError, "auth.py login"):
                action()
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=A), \
                patch.object(session, "request", side_effect=session.AuthRequired()):
            for action in (keys.play_credentials, keys.check):
                with self.assertRaisesRegex(ValueError, "auth.py login"):
                    action()
        self.prompt.assert_not_called()

    def test_session_mismatch_never_uses_another_accounts_link(self):
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=B), \
                patch.object(session, "request", return_value=(self.page().encode(), {})):
            for action in (keys.play_credentials, keys.check):
                with self.assertRaisesRegex(ValueError, "account") as error:
                    action()
                self.assertNotIn(MARKER, str(error.exception))
        self.prompt.assert_not_called()

    def test_redirected_profile_does_not_prompt_or_change_local_keys(self):
        with patch.object(session, "profile_redirected", return_value=True):
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [])
            for args in [("check",), (A,), ("clear", A)]:
                with self.assertRaises(session.Problem) as error:
                    cli(localai, "key", *args)
                self.assertEqual(error.exception.details["error_code"], "WINDOWS_PROFILE_REDIRECTED")
            with patch.dict(os.environ, BOTZONE_USER_ID=A):
                with self.assertRaises(session.Problem) as error:
                    cli(localai, "key", "check")
                self.assertEqual(error.exception.details["error_code"], "WINDOWS_PROFILE_REDIRECTED")
                with patch.dict(os.environ, BOTZONE_LOCALAI_KEY=MARKER):
                    self.assertEqual(cli(localai, "key", "check")["key_source"], "environment")
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_offline_status_exposes_account_without_external_key(self):
        cli(localai, "key", A)
        cli(localai, "key", B)
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=B), \
                patch.object(session, "protect", side_effect=AssertionError("Status decrypted a secret")):
            result = cli(localai, "key", "status")
            self.assertFalse(result["external"])
            self.assertEqual(result["external_account"], B)
            self.assertEqual(result["saved_accounts"], [A, B])
            os.environ["BOTZONE_USER_ID"] = "not-an-id"
            with self.assertRaisesRegex(ValueError, "BOTZONE_USER_ID"):
                cli(localai, "key", "status")

    def test_conflict_blocks_match_and_implicit_changes_even_with_a_key(self):
        for account in (A, B):
            cli(localai, "key", account)
        before = {a: keys.path_for(a).read_bytes() for a in (A, B)}
        game = dict(game="Amazons", game_id="game", min_players=2, max_players=2)
        bot = dict(game_id="game", version=1, version_id="c" * 24, disabled=False)
        for source in ("saved", "environment"):
            with self.subTest(source=source), patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=B), \
                    patch.object(session, "request", return_value=(self.page().encode(), {})), \
                    patch.object(play, "select_game", return_value=game), patch.object(play, "public_bot", return_value=bot), \
                    patch.object(play, "Client") as connection, \
                    patch.object(session, "protect", side_effect=AssertionError("Read a key before comparing accounts")):
                if source == "environment":
                    os.environ[keys.ENV_KEY] = MARKER
                self.assertEqual(cli(auth, "whoami")["account_id"], A)
                for args in (("key", "check"), ("key",), ("key", "clear"),
                             ("play", "Amazons", sys.executable, "simple", "me", B)):
                    with self.assertRaisesRegex(ValueError, "BOTZONE_USER_ID") as error:
                        cli(localai, *args)
                    self.assertIn(A, str(error.exception))
                    self.assertIn(B, str(error.exception))
                    self.assertNotIn(MARKER, str(error.exception))
                connection.assert_not_called()
                self.assertEqual({a: keys.path_for(a).read_bytes() for a in (A, B)}, before)
        self.assertEqual(self.prompt.call_count, 2)
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=B):
            self.assertEqual(cli(localai, "key", "clear", B)["account_id"], B)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A])
            self.assertEqual(keys.path_for(A).read_bytes(), before[A])

    def test_explicit_account_with_no_session_and_no_cookie_still_works(self):
        cli(localai, "key", A)
        cli(localai, "key", B)
        with patch.dict(os.environ, BOTZONE_USER_ID=B):
            info = cli(localai, "key", "check")
            self.assertEqual(info, dict(account_id=B, login_account=None, key_source="saved",
                                        available=False, authenticated=None))
            self.assertEqual(keys.play_credentials(),
                             (dict(account_id=B, login_account=None, key_source="saved"), MARKER))
            with patch.dict(os.environ, BOTZONE_LOCALAI_KEY="custom"):
                self.assertEqual(keys.play_credentials(),
                                 (dict(account_id=B, login_account=None, key_source="environment"), "custom"))

    def test_no_session_check_does_not_open_a_prompt(self):
        with patch.dict(os.environ, BOTZONE_USER_ID=A):
            self.assertEqual(cli(localai, "key", "check"),
                             dict(login_account=None, account_id=A, key_source="prompt",
                                  available=False, authenticated=None))
            self.prompt.assert_not_called()
            info, secret = keys.play_credentials()
            self.assertEqual((info["account_id"], info["key_source"], secret), (A, "prompt", MARKER))

    def test_changed_login_after_check_is_verified_again(self):
        cli(localai, "key", A)
        pages = [(self.page().encode(), {}), (self.page().replace(A, B).encode(), {})]
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=A), \
                patch.object(session, "request", side_effect=pages) as get:
            self.assertEqual(cli(localai, "key", "check")["login_account"], A)
            with self.assertRaisesRegex(ValueError, "BOTZONE_USER_ID"):
                keys.play_credentials()
            self.assertEqual(get.call_count, 2)

    def test_corrupt_session_never_falls_back_to_a_saved_key(self):
        cli(localai, "key", B)
        self.assertEqual(keys.play_credentials()[0]["account_id"], B)
        session.save_protected(session.location(), b"malformed")
        for action in (keys.check, keys.play_credentials):
            with self.assertRaises(session.AuthRequired):
                action()
        with patch.dict(os.environ, BOTZONE_USER_ID=B, BOTZONE_LOCALAI_KEY=MARKER):
            with self.assertRaises(session.AuthRequired):
                keys.play_credentials()
        self.assertTrue(keys.path_for(B).is_file())

    def test_matching_login_check_describes_real_source_without_decrypting(self):
        cli(localai, "key", A)
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo", BOTZONE_USER_ID=A), \
                patch.object(session, "request", return_value=(self.page().encode(), {})):
            with patch.object(session, "protect", side_effect=AssertionError("check read the saved key")):
                info = cli(localai, "key", "check")
                self.assertEqual(info, dict(login_account=A, account_id=A, key_source="saved",
                                            available=True, authenticated=None))
            selection, secret = keys.play_credentials()
            self.assertEqual(secret, MARKER)
            self.assertEqual(selection, {k: info[k] for k in selection})
            self.assertNotIn(MARKER, json.dumps(info))

    def test_missing_ambiguous_or_untrusted_links_fail_closed(self):
        path = f"/api/{A}/{MARKER}/localai"
        pages = [self.page(""), self.page() * 2, self.page().replace("frmLocalAIConfig", "other"),
                 self.page().replace("aConnectURL_localai", "other"),
                 self.page(f"/api/{B}/{MARKER}/localai"), self.page(f"https://other.invalid{path}"),
                 self.page(f"//other.invalid{path}"), self.page(f"http://www.botzone.org.cn{path}"),
                 self.page(path + "?q=1"), self.page(path.replace(MARKER, "%FF")),
                 self.page(path.replace(MARKER, "%0A")), self.page(path.replace(MARKER, "%xx"))]
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"):
            for index, page in enumerate(pages):
                with self.subTest(index=index), patch.object(session, "request", return_value=(page.encode(), {})):
                    with self.assertRaises(ValueError) as error:
                        keys.play_credentials()
                    self.assertNotIn(MARKER, str(error.exception))
                    self.assertNotIn("/api/", str(error.exception))
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_login_and_session_status_do_not_use_localai(self):
        with patch.dict(os.environ, BOTZONE_LOCALAI_KEY=MARKER), \
                patch("builtins.input", return_value="test@example.invalid"), \
                patch.object(auth, "login", return_value={"account_id": A}) as login, \
                patch.object(keys, "status", side_effect=AssertionError("Unexpected key lookup")):
            self.assertEqual(cli(auth, "login")["account_id"], A)
            login.assert_called_once_with("test@example.invalid", MARKER)
            self.prompt.assert_called_once_with("Botzone password: ")
            self.assertEqual(cli(auth, "status"), dict(saved=False, external=False, authenticated=None,
                                                       profile_redirected=False))
            self.assertEqual(os.environ[keys.ENV_KEY], MARKER)
        self.assertFalse(list(self.folder.iterdir()))

    def test_invalid_key_commands_never_change_configuration(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli(auth, "localai")
            for args in (("status", A), ("check", A), (A, B), ("clear", "bad-id")):
                with self.assertRaises(SystemExit):
                    cli(localai, "key", *args)
        self.prompt.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_key_commands_never_require_an_engine_or_start_a_match(self):
        with patch.object(localai, "play", side_effect=AssertionError("No match")), \
                patch.object(session, "credentials", side_effect=AssertionError("No login")):
            cli(localai, "key", A)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A])
            cli(localai, "key", "clear", A)

    def test_status_and_explicit_setup_do_not_require_login_or_reveal_secrets(self):
        result = cli(localai, "key", A)
        self.assertTrue(result["saved"])
        self.assertIsNone(result["authenticated"])
        self.assertNotIn(MARKER, json.dumps(result))
        self.assertIn(f"LocalAI key for account {A} (input hidden,", self.prompt.call_args.args[0])
        path = keys.path_for(A)
        if os.name == "nt":
            self.assertEqual(path.suffix, ".dpapi")
            self.assertNotIn(MARKER.encode(), path.read_bytes())
        else:
            self.assertEqual(path.suffix, ".key")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn("unencrypted", self.prompt.call_args.args[0])
        with patch.object(session, "protect", side_effect=AssertionError("Status decrypted the key")):
            status = cli(localai, "key", "status")
            self.assertNotIn("saved", status)
            self.assertEqual(status["saved_accounts"], [A])
            self.assertIsNone(status["authenticated"])
            self.assertNotIn(MARKER, json.dumps(status))
        self.assertEqual(keys.credential(A), MARKER)
        self.prompt.assert_called_once()

    def test_session_selects_account_and_clear_and_logout_are_independent(self):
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
        with patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), \
                patch.object(session.Session, "identity", return_value={"account_id": A}) as identify:
            self.assertEqual(cli(localai, "key")["account_id"], A)
            self.assertEqual(cli(localai, "key", "status")["saved_accounts"], [A])
            identify.assert_called_once_with()
            self.assertEqual(os.environ["BOTZONE_COOKIE"], "sid=demo")

    def test_external_override_does_not_modify_stored_key(self):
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
        cli(localai, "key", A)
        for failure in (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            self.prompt.side_effect = failure
            with self.assertRaisesRegex(ValueError, "canceled"):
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
        cli(localai, "key", A)
        for raw in (keys.path_for(A).read_bytes(), b"damaged"):
            keys.path_for(B).write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "localai.py key " + B) as err:
                keys.credential(B)
            self.assertNotIn(MARKER, str(err.exception))
        self.prompt.assert_called_once()

    def test_saved_key_is_checked_before_use(self):
        cli(localai, "key", A)
        path = keys.path_for(A)
        if os.name == "posix":
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "Invalid saved LocalAI credentials"):
                keys.credential(A)
            path.chmod(0o600)
            actual = path.rename(path.with_suffix(".original"))
            path.symlink_to(actual)
            with self.assertRaisesRegex(ValueError, "Invalid saved LocalAI credentials"):
                keys.credential(A)
            with self.assertRaisesRegex(ValueError, "safely access"):
                cli(localai, "key", "clear", A)
            self.assertTrue(actual.is_file())
        else:
            path.write_bytes(f"{A}\n{MARKER}".encode())
            with self.assertRaisesRegex(ValueError, "Invalid saved LocalAI credentials"):
                keys.credential(A)

    def test_temporary_input_and_missing_key_never_persist(self):
        self.assertEqual(keys.credential(A), MARKER)
        self.assertFalse(keys.path_for(A).exists())
        with patch.object(session, "interactive", return_value=False):
            with self.assertRaisesRegex(ValueError, "LOCALAI_KEY_REQUIRED.*localai.py key " + B):
                keys.credential(B)
            with self.assertRaisesRegex(ValueError, "interactive terminal"):
                cli(localai, "key", A)
        self.prompt.assert_called_once()

    def test_no_plaintext_fallback_without_protected_storage(self):
        with patch.object(keys, "CAN_SAVE", False):
            self.assertFalse(cli(localai, "key", "status")["can_save"])
            with self.assertRaisesRegex(ValueError, "Local storage"):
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
