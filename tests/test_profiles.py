"""Personal profiles with local fixtures and a fake logged-in account."""

import hashlib
import io
import struct
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from cli_helpers import BOT, GAME, cli, skill
from _botzone import profiles, session
from _botzone.forms import Rejected

profile = skill("profile")


def card(account=BOT, name="OldName"):
    return f'''<a href="/account/{GAME}">unrelated</a>
    <div itemscope itemtype="http://schema.org/Person">
    <img src="/avatar/{account}.png?large=true"><div>
    <a href="/account/{account}"><span itemprop="name">{name}</span></a>
    <span class="label label-danger">4 级</span>
    <small itemprop="birthDate" datetime="2025-02-01T00:00:00Z"></small></div></div>
    <span itemprop="name">BotName</span>'''


def png(w, h):
    def chunk(tag, b):
        return struct.pack(">I", len(b)) + tag + b + struct.pack(">I", zlib.crc32(tag + b))

    header = struct.pack(">2I5B", w, h, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(bytes(h * (w + 1)))) + chunk(b"IEND", b""))


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.avatar = self.folder / "my avatar.png"
        self.avatar.write_bytes(png(2, 2))
        self.client = Mock()
        self.client.identity.return_value = {"account_id": BOT}
        self.client.fetch.return_value = (b'{"success":true}', {})
        self.page = Mock(return_value=card())
        self.images = Mock(return_value=(png(1, 1), {}))
        for ctx in (patch.object(session, "location", return_value=self.folder / "session"),
                    patch.object(session, "Session", return_value=self.client),
                    patch.object(profiles, "page", self.page), patch.object(profiles, "get", self.images)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_public_profile_without_credentials_and_logged_in_self(self):
        with patch.object(session, "Session", side_effect=AssertionError("unexpected login")):
            result = cli(profile, "info", BOT)
        self.page.assert_called_once_with("/account/" + BOT)
        self.assertEqual(result["nickname"], "OldName")
        self.assertEqual(result["level"], 4)
        self.assertEqual(result["created_at"], "2025-02-01T00:00:00Z")
        self.assertEqual(result, cli(profile, "info"))
        self.client.identity.assert_called_once()
        self.images.assert_not_called()

    def test_wrong_missing_or_ambiguous_profile_stops(self):
        for html in (card(GAME), "", card() * 2, card().replace("/avatar/" + BOT, "/avatar/" + GAME),
                     card().replace('itemprop="name"', 'class="name"')):
            self.page.return_value = html
            with self.assertRaises(ValueError):
                cli(profile, "edit", "nickname", "MoonChime")
        self.client.fetch.assert_not_called()

    def test_invalid_cli_never_writes(self):
        for args in (["password", "fake"], ["nickname", "New", "--app", BOT],
                     ["nickname", "New", "--apply", BOT, "--apply", BOT]):
            with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                cli(profile, "edit", *args)
        for name in ("ab", "1starts", "with space", "a" * 19, "a/b", "表情😁"):
            with self.assertRaises(ValueError):
                cli(profile, "edit", "nickname", name)
        self.client.identity.assert_not_called()

    def test_identity_check_cannot_admit_a_late_preview(self):
        args = ("edit", "nickname", "First")

        def account_check():
            self.client.identity.side_effect = None
            with self.assertRaisesRegex(ValueError, "Another process"):
                cli(profile, *args)
            return {"account_id": BOT}

        self.client.identity.side_effect = account_check
        with self.assertRaisesRegex(ValueError, "Preview this operation first"):
            cli(profile, *args, "--apply", BOT)
        self.client.fetch.assert_not_called()

    def test_another_task_cannot_borrow_or_replace_a_nickname_change(self):
        args = ("edit", "nickname", "First")
        self.assertNotIn("preview_id", cli(profile, *args))
        with patch.dict("os.environ", CODEX_THREAD_ID="background"):
            with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                cli(profile, *args, "--apply", BOT)
            cli(profile, "edit", "nickname", "Other")
        self.page.side_effect = [card(), card(name="First")]
        self.assertTrue(cli(profile, *args, "--apply", BOT)["changed"])
        self.client.fetch.assert_called_once()

    def test_nickname_posts_one_field_once_and_verifies(self):
        args = ("edit", "nickname", "月光_42")
        with self.assertRaisesRegex(ValueError, "Preview this operation first"):
            cli(profile, *args, "--apply", BOT)
        preview = cli(profile, *args)
        self.assertTrue(preview["dry_run"])
        self.assertEqual((preview["before"], preview["after"]), ("OldName", "月光_42"))
        self.client.fetch.assert_not_called()
        self.page.side_effect = [card(), card(name="月光_42")]
        self.assertTrue(cli(profile, *args, "--apply", BOT)["changed"])
        self.client.require.assert_called_once_with(BOT)
        self.assertEqual(self.client.fetch.call_args.args, ("/config/changenick",))
        self.assertEqual(parse_qs(self.client.fetch.call_args.kwargs["data"].decode()), {"nick": ["月光_42"]})
        with self.assertRaises(ValueError):
            cli(profile, *args, "--apply", BOT)
        self.client.fetch.assert_called_once()
        self.images.assert_not_called()

    def test_unchanged_wrong_account_and_stale_preview(self):
        args = ("edit", "nickname", "OldName")
        self.assertFalse(cli(profile, *args)["change_required"])
        self.assertFalse(cli(profile, *args, "--apply", BOT)["changed"])
        args = ("edit", "nickname", "NewName")
        cli(profile, *args)
        with self.assertRaisesRegex(ValueError, "account"):
            cli(profile, *args, "--apply", GAME)
        self.page.return_value = card(name="Changed")
        with self.assertRaisesRegex(ValueError, "Preview again"):
            cli(profile, *args, "--apply", BOT)
        cli(profile, *args)
        self.client.require.side_effect = session.AuthRequired()
        with self.assertRaises(session.AuthRequired):
            cli(profile, *args, "--apply", BOT)
        self.client.fetch.assert_not_called()

    def test_invalid_or_replaced_avatar_never_uploaded(self):
        args = ("edit", "avatar", self.avatar)
        for data in (b"not image", png(1, 2), png(2, 2)[:-5], b"\xff\xd8\xff\xd9"):
            self.avatar.write_bytes(data)
            with self.assertRaises(ValueError):
                cli(profile, *args)
        self.avatar.write_bytes(png(2, 2))
        cli(profile, *args)
        self.avatar.write_bytes(png(3, 3))
        with self.assertRaisesRegex(ValueError, "Preview again"):
            cli(profile, *args, "--apply", BOT)
        cli(profile, *args)
        self.images.return_value = (png(4, 4), {})
        with self.assertRaises(ValueError):
            cli(profile, *args, "--apply", BOT)
        self.client.fetch.assert_not_called()

    def test_avatar_file_only_in_apply_and_never_sent_to_public_page(self):
        args = ("edit", "avatar", self.avatar)
        plan = cli(profile, *args)
        self.assertEqual(plan["after"]["width"], 2)
        self.assertEqual(plan["after"]["sha256"], hashlib.sha256(png(2, 2)).hexdigest())
        self.client.fetch.assert_not_called()
        self.images.side_effect = [(png(1, 1), {}), (png(2, 2), {})]
        result = cli(profile, *args, "--apply", BOT)
        self.assertEqual(result["verification"], "exact_bytes")
        self.assertEqual(self.client.fetch.call_args.args, ("/config/changeavatar",))
        payload = self.client.fetch.call_args.kwargs["data"]
        self.assertEqual(payload.count(b"Content-Disposition:"), 1)
        self.assertIn(b'name="avatar"; filename="avatar.png"', payload)
        self.assertIn(b"Content-Type: image/png", payload)
        self.assertIn(png(2, 2), payload)
        for call in self.images.call_args_list:
            self.assertTrue(call.args[0].startswith(f"/avatar/{BOT}.png?large=true&v="))
            self.assertFalse(call.kwargs)

    def test_avatar_reencoding_is_not_proof_of_identical_bytes(self):
        args = ("edit", "avatar", self.avatar)
        cli(profile, *args)
        self.images.side_effect = [(png(1, 1), {}), (png(3, 3), {})]
        self.assertEqual(cli(profile, *args, "--apply", BOT)["verification"], "avatar_changed")

    def test_limited_verification_keeps_phase_and_delay(self):
        from _botzone import RateLimited
        args = ("edit", "nickname", "NewName")
        cli(profile, *args)
        self.page.side_effect = [card(), RateLimited(after=25)]
        with self.assertRaises(session.Uncertain) as failed:
            cli(profile, *args, "--apply", BOT)
        info = failed.exception.details
        self.assertEqual((info["error_code"], info["phase"], info["retry_after"]), ("RATE_LIMITED", "verify", 25))
        self.assertEqual(info["next_command"], ["profile.py", "info", BOT])
        self.client.fetch.assert_called_once()

    def test_unconfirmed_writes_never_retry(self):
        for field, value in (("nickname", "Updated"), ("avatar", self.avatar)):
            args = ("edit", field, value)
            for response in ((b'{"success":true}', {}), (b"<html>unknown</html>", {}), session.Uncertain()):
                self.client.fetch.reset_mock()
                self.client.fetch.side_effect = [response]
                cli(profile, *args)
                with self.assertRaisesRegex(session.Uncertain, "Do not retry automatically"):
                    cli(profile, *args, "--apply", BOT)
                with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                    cli(profile, *args, "--apply", BOT)
                self.client.fetch.assert_called_once()

    def test_timeout_only_reads_back_after_submission(self):
        for field, value in (("nickname", "NewName"), ("avatar", self.avatar)):
            with self.subTest(field=field):
                self.client.fetch.reset_mock()
                self.client.fetch.side_effect = session.Uncertain("timeout")
                args = ("edit", field, value)
                cli(profile, *args)
                if field == "nickname":
                    self.page.side_effect = [card(), card(name=value)]
                else:
                    self.images.side_effect = [(png(1, 1), {}), (png(2, 2), {})]
                result = cli(profile, *args, "--apply", BOT)
                self.assertFalse(result["acknowledged"])
                self.assertTrue(result["changed"])
                if field == "nickname":
                    self.assertEqual((result["nickname"], result["before"]), (value, "OldName"))
                else:
                    self.assertEqual(result["verification"], "exact_bytes")
                self.client.fetch.assert_called_once()
                self.page.side_effect = self.images.side_effect = None

    def test_different_avatar_after_timeout_is_not_verified(self):
        args = ("edit", "avatar", self.avatar)
        cli(profile, *args)
        self.client.fetch.side_effect = session.Uncertain()
        self.images.side_effect = [(png(1, 1), {}), (png(3, 3), {})]
        with self.assertRaisesRegex(session.Uncertain, f"info {BOT}"):
            cli(profile, *args, "--apply", BOT)
        self.client.fetch.assert_called_once()
        self.assertEqual(self.images.call_count, 3)

    def test_wrong_preview_or_missing_session_never_posts(self):
        with patch.object(session, "Session", side_effect=session.AuthRequired()):
            for args in (("info",), ("edit", "nickname", "NewName"), ("edit", "avatar", self.avatar)):
                with self.assertRaises(session.AuthRequired):
                    cli(profile, *args)
        self.page.assert_not_called()
        cli(profile, "edit", "avatar", self.avatar)
        cli(profile, "edit", "nickname", "NewName")
        with self.assertRaisesRegex(ValueError, "Preview this operation first") as caught:
            cli(profile, "edit", "avatar", self.avatar, "--apply", BOT)
        self.assertEqual(caught.exception.details["error_code"], "PREVIEW_REQUIRED")
        self.client.fetch.assert_not_called()

    def test_jpeg_and_corrupted_image_headers(self):
        # Tiny grayscale frame and scan segments, plus a comment marker before the frame.
        header = bytes.fromhex("ffd8 fffe 0004 4142 ffc0 000b 08 0002 0002 01 011100")
        scan = bytes.fromhex("ffda 0008 010100 003f00 00 ffd9")
        sample = header + scan
        self.assertEqual(profiles.image_size(sample), ("jpg", 2, 2))
        self.avatar.write_bytes(sample)
        args = ("edit", "avatar", self.avatar)
        self.assertEqual(cli(profile, *args)["after"]["format"], "jpg")
        self.images.side_effect = [(png(1, 1), {}), (sample, {})]
        self.assertEqual(cli(profile, *args, "--apply", BOT)["verification"], "exact_bytes")
        self.assertIn(b"Content-Type: image/jpeg", self.client.fetch.call_args.kwargs["data"])
        malformed = png(2, 2)
        for data in (header + b"\xff\xd9", malformed[:22] + b"x" + malformed[23:]):
            with self.assertRaises(ValueError):
                profiles.image_size(data)

    def test_identical_avatar_skips_submission(self):
        args = ("edit", "avatar", self.avatar)
        self.images.return_value = (png(2, 2), {})
        self.assertFalse(cli(profile, *args)["change_required"])
        self.assertFalse(cli(profile, *args, "--apply", BOT)["changed"])
        self.client.fetch.assert_not_called()

    def test_missing_optional_fields_are_unknown(self):
        self.page.return_value = card().replace("birthDate", "omitted").replace("4 级", "")
        result = cli(profile, "info", BOT)
        self.assertIsNone(result["level"])
        self.assertIsNone(result["created_at"])

    def test_rejected_nickname_is_not_reported_as_success(self):
        self.client.fetch.return_value = (b'{"success":false,"message":"private data"}', {})
        cli(profile, "edit", "nickname", "Busy")
        with self.assertRaises(Rejected) as error:
            cli(profile, "edit", "nickname", "Busy", "--apply", BOT)
        self.assertNotIn("private data", str(error.exception))
