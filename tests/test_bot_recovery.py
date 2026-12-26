"""Exercise the public CLI against simulated HTTP, including the 66b96eb partial create."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cli_helpers import cli, skill
from bot_site import BOT, GAME, OTHER, OWNER, VERSION, Site
from _botzone import ladder_state, session, writes
from _botzone.session import Uncertain

bot_cli = skill("bot")
ladder_cli = skill("ladder")

CREATE = "/mybots/create"
EDIT = "/mybots/modify"


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.file = self.base / "player.rs"
        self.site = Site()
        self.file.write_bytes(self.site.source)
        for mock in (patch.object(session, "location", return_value=self.base / "state" / "session"),
                     patch.object(ladder_state, "temporary_profile", return_value=False),
                     patch.dict(os.environ, {"BOTZONE_COOKIE": "offline=demo"}),
                     patch("urllib.request.OpenerDirector.open", side_effect=self.site.open),
                     patch("socket.socket.connect", side_effect=AssertionError("offline only")),
                     patch("time.sleep")):
            mock.start()
            self.addCleanup(mock.stop)
        self.create = ("create", "Ataxx", "Demo", "rs", "simple", self.file, "--persistent")

    def bot(self, *args):
        return cli(bot_cli, *args)

    def pending(self):
        return self.bot("pending")["operations"]

    def interrupted(self, args):
        preview = self.bot(*args)
        self.assertNotIn("preview_id", preview)
        with self.assertRaises(Uncertain) as caught:
            self.bot(*args, "--apply", OWNER)
        return caught.exception.details

    def partial(self, public=False):
        self.site.ignore_create = {"simpleio", "enable_keep_running"}
        args = self.create + (("--public",) if public else ())
        details = self.interrupted(args)
        token = details["operation_id"]
        self.assertTrue(details["created"] and details["source_verified"] and details["repairable"])
        self.assertEqual(details["status"], "partial")
        self.assertEqual(details["differences"], {k: {"expected": True, "actual": False}
                                                 for k in ("simple_io", "persistent")})
        saved, = self.pending()
        self.assertEqual(saved["operation_id"], token)
        self.assertEqual((saved["game"], saved["game_id"], saved["name"]), ("Ataxx", GAME, "Demo"))
        return token

    def test_private_exports_require_owner_and_complete_response(self):
        self.site.versions = [VERSION]
        for args in (("source", BOT, "0"), ("diff", BOT, "0", "0")):
            with self.assertRaises(ValueError):
                self.bot(*args, "--private")
        dest = self.base / "backup"
        with patch.object(self.site, "author", OTHER), self.assertRaises(ValueError):
            self.bot("export", BOT, dest, "all", "--private")
        self.assertFalse(dest.exists())

        def truncated(req, **kwargs):
            reply = self.site.open(req, **kwargs)
            if "viewsrc" in req.full_url:
                reply.headers["Content-Length"] = "10000"
            return reply

        with patch("urllib.request.OpenerDirector.open", side_effect=truncated), self.assertRaises(ValueError):
            self.bot("export", BOT, dest, "all", "--private")
        self.assertFalse(list(dest.rglob("*.rs")))

    def test_malformed_ownership_and_disabled_controls_are_blockers(self):
        self.site.versions = [VERSION]
        html = self.site.listing()
        with patch.object(self.site, "listing", return_value=html.replace(GAME, "", 1)), self.assertRaises(ValueError):
            self.bot("check", *self.create[1:])
        for name in ("id", "source", "description", "code"):
            modified = html.replace(f'name="{name}"', f'name="{name}" disabled')
            with patch.object(self.site, "listing", return_value=modified), self.assertRaises(ValueError):
                self.bot("publish", BOT, self.file)
        for field in ("simpleio", "enable_keep_running", "opensource"):
            key = f'<input type="checkbox" name="{field}"'
            modified = html.replace(key, "<fieldset disabled>" + key).replace("</form>", "</fieldset></form>")
            with patch.object(self.site, "listing", return_value=modified):
                self.assertIn("switches", self.bot("check", *self.create[1:])["blockers"])
                with self.assertRaises(ValueError):
                    self.bot("edit", BOT, "description", "new")
        self.site.versions = []
        with patch.object(ladder_state, "temporary_profile", return_value=True):
            for cmd in (self.create, ("check", *self.create[1:])):
                with self.assertRaises(ValueError):
                    self.bot(*cmd)
        self.assertFalse(self.site.posts)

    def test_explicit_description_cannot_hide_a_concurrent_change(self):
        self.site.versions = [VERSION]
        args = ("publish", BOT, self.file, "--description", "target")
        self.bot(*args)
        self.site.description = "elsewhere"
        with self.assertRaises(ValueError):
            self.bot(*args, "--apply", OWNER)
        self.assertFalse(self.site.posts)

    def test_metadata_cannot_embed_arbitrary_objects_in_diagnostics(self):
        token = self.partial()
        bad = dict(self.site.detail(), desc={"cookie": "SECRET"})
        with patch.object(self.site, "detail", return_value=bad), self.assertRaises(Uncertain) as caught:
            self.bot("repair", token)
        self.assertNotIn("SECRET", str(caught.exception.details) + str(self.pending()))

    def test_public_receipt_is_actionable_even_when_the_site_goes_offline(self):
        self.site.replies[CREATE] = dict(success=True, bot=dict(_id=BOT, opensource=True))
        require = session.Session.require

        def fail_after_post(client, account):
            if self.site.posts:
                raise TimeoutError()
            return require(client, account)

        with patch.object(session.Session, "require", fail_after_post):
            result = self.interrupted(self.create)
        for item in (result, self.pending()[0]):
            self.assertEqual((item["status"], item["error_code"]), ("conflict", "VISIBILITY_CONFLICT"))
        self.assertEqual(len(self.site.posts), 1)

    def assert_public_listing_survives_a_failed_detail_read(self, args):
        send = self.site.post

        def unexpected_visibility(path, req):
            response = send(path, req)
            self.site.public = True
            return response

        def request(req, **kwargs):
            if self.site.posts and "/mybots/detail/" in req.full_url:
                raise TimeoutError()
            return self.site.open(req, **kwargs)

        with patch.object(self.site, "post", unexpected_visibility), \
                patch("urllib.request.OpenerDirector.open", side_effect=request):
            result = self.interrupted(args)
            saved, = self.pending()
            for item in (result, saved):
                self.assertEqual(item["error_code"], "VISIBILITY_CONFLICT")
                self.assertFalse(item["repairable"])
            self.site.public = False
            with self.assertRaises(Uncertain) as interrupted:
                self.bot(*saved["next_command"][1:])
            for item in (interrupted.exception.details, self.pending()[0]):
                self.assertNotIn("differences", item)
                self.assertEqual(item["previous_differences"], saved["differences"])
                self.assertFalse(item["repairable"])
        self.assertEqual(len(self.site.posts), 1)

    def test_create_public_listing_precedes_detail_timeout(self):
        self.assert_public_listing_survives_a_failed_detail_read(self.create)

    def test_publish_public_listing_precedes_detail_timeout(self):
        self.site.versions = [VERSION]
        self.assert_public_listing_survives_a_failed_detail_read(("publish", BOT, self.file))

    def test_edit_public_listing_precedes_detail_timeout(self):
        self.site.versions = [VERSION]
        self.assert_public_listing_survives_a_failed_detail_read(("edit", BOT, "description", "updated"))

    def test_unexpected_public_source_takes_priority_over_version_drift(self):
        self.site.replies[CREATE] = dict(success=True, botid=BOT)
        detail = self.site.detail

        def newer_version():
            result = detail()
            result["versions"].append(dict(_id=OTHER, disabled=False))
            return dict(result, opensource=True)

        with patch.object(self.site, "detail", newer_version):
            error = self.interrupted(self.create)
        for item in (error, self.pending()[0]):
            self.assertEqual(item["error_code"], "VISIBILITY_CONFLICT")
            self.assertFalse(item["repairable"])
        self.assertEqual(len(self.site.posts), 1)

    def test_malformed_receipt_cannot_hide_contradictory_version(self):
        self.site.ignore_create = {"simpleio"}
        self.site.replies[CREATE] = dict(success=True, version_id=OTHER, bot=dict(_id=BOT, versions={"bad": True}))
        details = self.interrupted(self.create)
        self.assertEqual(details["error_code"], "TARGET_CONFLICT")
        op = details["operation_id"]
        for cmd in (("repair", op), ("repair", op, "--reconcile")):
            with self.assertRaises(Uncertain) as caught:
                self.bot(*cmd)
            self.assertEqual(caught.exception.details["error_code"], "TARGET_CONFLICT")
        self.assertEqual(len(self.site.posts), 1)

    def test_top_level_identity_binds_create_without_a_nested_bot(self):
        self.site.replies[CREATE] = dict(success=True, botid=OTHER, version_id=OTHER)
        op = self.interrupted(self.create)["operation_id"]
        with self.assertRaises(Uncertain):
            self.bot("repair", op)
        self.assertEqual(self.pending()[0]["bot_id"], OTHER)

    def test_publish_cannot_accept_a_different_base_in_the_response(self):
        self.site.versions = [VERSION]
        self.site.replies[CREATE] = dict(success=True, bot=dict(_id=BOT, versions=[{"_id": GAME}, {"_id": OTHER}]))
        args = ("publish", BOT, self.file)
        details = self.interrupted(args)
        self.assertEqual(details["status"], "conflict")
        with self.assertRaises(Uncertain) as caught:
            self.bot("repair", details["operation_id"], "--reconcile")
        self.assertEqual(caught.exception.details["status"], "conflict")

    def test_conflict_invalidates_previous_public_authorization(self):
        token = self.partial(True)
        code = self.bot("repair", token)["confirmation"]
        with patch.object(self.site, "public", False), self.assertRaises(Uncertain):
            self.bot("repair", token, "--reconcile")
        with self.assertRaises(ValueError):
            self.bot("repair", token, code, "--apply", OWNER)
        self.assertEqual(len(self.site.posts), 1)

    def test_edit_rejects_bad_author_even_if_readback_matches(self):
        self.site.versions = [VERSION]
        self.site.replies[EDIT] = dict(success=True, bot=dict(_id=BOT, user={"_id": OTHER}))
        args = ("edit", BOT, "persistent", "on")
        self.bot(*args)
        for tail in (("--apply", OWNER), ("--reconcile",)):
            with self.assertRaises(Uncertain):
                self.bot(*args, *tail)
        self.assertEqual(len(self.site.posts), 1)

    def test_create_repair_and_finish_without_resending_source(self):
        token = self.partial()
        self.file.unlink()
        with self.assertRaises(Uncertain):
            self.bot(*self.create, "--reconcile")
        preview = self.bot("repair", token)
        self.assertFalse(preview["confirmation_required"])
        result = self.bot("repair", token, "--apply", OWNER)
        self.assertTrue(result["repaired"] and result["source_verified"] and result["settings_verified"])
        self.assertEqual(result["version_id"], VERSION)
        self.assertEqual(self.pending(), [])
        self.assertEqual([p for p, _ in self.site.posts], [CREATE, EDIT])
        self.assertEqual(self.site.posts[1][1], {"botid": BOT, "description": "Ataxx",
                                                "simpleio": "true", "enable_keep_running": "true"})
        self.assertFalse(self.site.public)

    def test_creation_reserves_name_and_id_for_ladder_and_management(self):
        token = self.partial()
        before = self.pending()
        for args in (self.create, ("edit", BOT, "persistent", "on"), ("delete", BOT), ("publish", BOT, self.file)):
            with self.assertRaises(Uncertain):
                self.bot(*args)
        for command in (("join", BOT), ("leave", BOT), ("challenge", BOT, "highest")):
            with self.assertRaises(Uncertain) as failure:
                cli(ladder_cli, *command)
            self.assertEqual(failure.exception.details["error_code"], "PENDING_OPERATION")
        self.assertEqual(self.pending(), before)
        self.assertEqual(len(self.site.posts), 1)
        self.assertEqual(token, before[0]["operation_id"])

    def test_repair_lost_reply_and_second_repair_rejected(self):
        token = self.partial()
        self.site.timeout.add(EDIT)
        self.bot("repair", token)
        args = ("repair", token, "--apply", OWNER)
        with self.assertRaises(Uncertain):
            self.bot(*args)
        self.assertEqual(self.pending()[0]["repair_status"], "sending")
        self.assertTrue(self.bot("repair", token, "--reconcile")["reconciled"])
        with self.assertRaises(ValueError):
            self.bot(*args)
        self.assertEqual(len(self.site.posts), 2)

    def test_partial_repair_does_not_authorize_another_post(self):
        token = self.partial()
        self.site.ignore_modify = {"simpleio"}
        self.bot("repair", token)
        args = ("repair", token, "--apply", OWNER)
        for request in (args, args, ("repair", token), ("repair", token, "--reconcile")):
            with self.assertRaises(Uncertain) as failure:
                self.bot(*request)
            self.assertFalse(failure.exception.details["repairable"])
        self.assertEqual(len(self.site.posts), 2)
        self.assertTrue(self.pending())

    def test_changed_settings_remain_visible_after_a_stale_repair_is_stopped(self):
        token = self.partial()
        for tail in ((), ("--apply", OWNER)):
            with self.subTest(tail=tail):
                self.bot("repair", token)
                with patch.object(self.site, "simple", True), self.assertRaises(ValueError):
                    self.bot("repair", token, *tail)
                item, = self.pending()
                self.assertEqual(item["differences"], {"persistent": dict(expected=True, actual=False)})
                self.assertTrue(item["source_verified"] and item["repairable"])
                self.assertEqual(item["next_command"], ["bot.py", "repair", token])
                self.assertEqual(len(self.site.posts), 1)

    def test_drift_before_repair_blocks_submission(self):
        token = self.partial()
        for attr, val in (("source", b"changed"), ("public", True), ("author", OTHER), ("bot", OTHER),
                          ("simple", True), ("description", "other"), ("versions", [VERSION, OTHER]),
                          ("versions", [OTHER]), ("game", OTHER), ("ranked", True)):
            with self.subTest(attr=attr):
                self.bot("repair", token)
                with patch.object(self.site, attr, val), self.assertRaises(ValueError):
                    self.bot("repair", token, "--apply", OWNER)
                self.assertEqual(len(self.site.posts), 1)
                self.assertTrue(self.pending())

    def test_repair_public_requires_own_preview_and_fresh_confirmation(self):
        token = self.partial(True)
        first = self.bot("repair", token)
        self.assertTrue(first["confirmation_required"])
        self.assertTrue(first["confirmation"].startswith("public-"))
        with self.assertRaises(ValueError):
            self.bot("repair", token, "--apply", OWNER)
        self.bot("repair", token)
        with self.assertRaises(ValueError):
            self.bot("repair", token, first["confirmation"], "--apply", OWNER)
        self.assertEqual(len(self.site.posts), 1)
        latest = self.bot("repair", token)
        self.bot("repair", token, latest["confirmation"], "--apply", OWNER)
        self.assertEqual(self.site.posts[-1][1]["opensource"], "true")

    def test_source_drift_and_version_id_conflict_stop(self):
        self.site.timeout.add(CREATE)
        token = self.interrupted(self.create)["operation_id"]
        with patch.object(self.site, "source", b"other"), self.assertRaises(Uncertain) as failure:
            self.bot("repair", token, "--reconcile")
        self.assertEqual(failure.exception.details["error_code"], "SOURCE_MISMATCH")
        self.site.versions = [OTHER]
        with self.assertRaises(Uncertain) as failure:
            self.bot("repair", token)
        self.assertEqual(failure.exception.details["error_code"], "TARGET_CONFLICT")
        self.assertEqual(len(self.site.posts), 1)

    def test_unknown_create_record_never_invents_an_id_or_authorizes_repair(self):
        token = self.partial()
        path, record = next(writes.pending_bots(writes.bot_directory(OWNER), OWNER))
        del record["operation_id"]
        writes.persist(path, record)
        original = path.read_bytes()
        for action in (("pending",), ("repair", token), (*self.create, "--reconcile"), ("delete", BOT)):
            with self.subTest(action=action), self.assertRaises(Uncertain) as error:
                self.bot(*action)
            self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
        with self.assertRaises(Uncertain):
            cli(ladder_cli, "join", BOT)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.site.posts), 1)

    def test_unreadable_or_wrong_case_journal_blocks_other_writes(self):
        self.partial()
        path, _ = next(writes.pending_bots(writes.bot_directory(OWNER), OWNER))
        data = path.read_bytes()
        with patch.object(Path, "iterdir", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.pending()
        renamed = path.rename(path.with_suffix(".tmp")).rename(path.with_suffix(".JSON"))
        with self.assertRaises(Uncertain) as error:
            cli(ladder_cli, "join", BOT)
        self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
        self.assertEqual(renamed.read_bytes(), data)
        self.assertEqual(len(self.site.posts), 1)

    def test_operation_id_alone_does_not_authorize_recovery(self):
        token = self.partial()
        path, state = next(writes.pending_bots(writes.bot_directory(OWNER), OWNER))
        invalid_states = [dict(state, repair_status="unknown"), {k: v for k, v in state.items() if k != "format"}]
        for change in (dict(game_id="bad"), dict(name="Replaced"), dict(expected_version=1), dict(bytes=-5)):
            invalid_states.append(dict(state, plan=dict(state["plan"], **change)))
        for missing in ("sha256", "bot_id", "open_source"):
            invalid_states.append(dict(state, plan={k: v for k, v in state["plan"].items() if k != missing}))
        for invalid in invalid_states:
            writes.persist(path, invalid)
            original = path.read_bytes()
            for tail in ((), ("--apply", OWNER), ("--reconcile",)):
                with self.assertRaises(Uncertain) as error:
                    self.bot("repair", token, *tail)
                self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
                self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.site.posts), 1)

    def test_unrecognized_edit_record_cannot_be_confirmed_with_less_evidence(self):
        self.site.versions = [VERSION]
        self.site.timeout.add(EDIT)
        args = ("edit", BOT, "persistent", "on")
        self.interrupted(args)
        path, record = next(writes.pending_bots(writes.bot_directory(OWNER), OWNER))
        for change in ("version_ids", "response_id"):
            with self.subTest(change=change):
                bad = dict(record, plan=dict(record["plan"]))
                if change == "version_ids":
                    del bad["plan"][change]
                else:
                    bad[change] = "invalid"
                writes.persist(path, bad)
                original = path.read_bytes()
                with self.assertRaises(Uncertain) as error:
                    self.bot(*args, "--reconcile")
                self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
                self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.site.posts), 1)

    def test_changed_repair_evidence_revokes_peer_preview_even_after_reversion(self):
        token = self.partial()
        self.bot("repair", token)
        with patch.dict(os.environ, WT_SESSION="peer"), patch.object(self.site, "simple", True):
            other = self.bot("repair", token)
            self.assertEqual(set(other["differences"]), {"persistent"})
        with self.assertRaisesRegex(ValueError, "Preview this operation first"):
            self.bot("repair", token, "--apply", OWNER)
        self.assertEqual(len(self.site.posts), 1)
        self.assertEqual(self.pending()[0]["operation_id"], token)

    def test_peer_reconcile_preserves_matching_repair_but_cannot_authorize_it(self):
        token = self.partial()
        self.bot("repair", token)
        with patch.dict(os.environ, CODEX_THREAD_ID="peer"):
            with self.assertRaises(Uncertain):
                self.bot("repair", token, "--reconcile")
            with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                self.bot("repair", token, "--apply", OWNER)
        self.assertTrue(self.bot("repair", token, "--apply", OWNER)["repaired"])
        self.assertEqual([p for p, _ in self.site.posts], [CREATE, EDIT])

    def test_delete_confirmations_are_local_to_the_previewing_window(self):
        self.site.versions = [VERSION]
        args = ("delete", BOT)
        code = self.bot(*args)["confirmation"]
        with patch.dict(os.environ, WT_SESSION="peer"):
            other = self.bot(*args)["confirmation"]
            self.assertNotEqual(code, other)
            with self.assertRaises(ValueError):
                self.bot(*args, code, "--apply", OWNER)
        self.assertFalse(self.site.posts)
        self.assertTrue(self.bot(*args, code, "--apply", OWNER)["deleted"])
        self.assertEqual(len(self.site.posts), 1)

    def test_another_window_cannot_replace_the_reviewed_source(self):
        self.bot(*self.create)
        self.file.write_bytes(b"other version")
        with patch.dict(os.environ, BOTZONE_TASK_ID="second"):
            self.bot(*self.create)
        with self.assertRaises(ValueError):
            self.bot(*self.create, "--apply", OWNER)
        self.assertFalse(self.site.posts)

    def test_uncertain_delete_reserves_name_after_disappearance(self):
        self.site.versions = [VERSION]
        self.site.timeout.add("/mybots/delete")
        code = self.bot("delete", BOT)["confirmation"]
        with self.assertRaises(Uncertain):
            self.bot("delete", BOT, code, "--apply", OWNER)
        with self.assertRaises(Uncertain):
            self.bot(*self.create)
        with patch.object(self.site, "versions", [VERSION, OTHER]), self.assertRaises(Uncertain) as conflict:
            self.bot("delete", BOT, "--reconcile")
        self.assertEqual(conflict.exception.details["error_code"], "TARGET_CONFLICT")
        self.assertEqual(len(self.pending()), 1)
        self.assertTrue(self.bot("delete", BOT, "--reconcile")["deleted"])
        self.assertTrue(self.bot(*self.create)["ready_to_submit"])

    def test_switch_requires_the_version_and_settings_actually_previewed(self):
        self.site.versions = [VERSION]
        cli(ladder_cli, "join", BOT)
        self.site.running = True
        with patch.dict(os.environ, BOTZONE_TASK_ID="other"):
            cli(ladder_cli, "join", BOT)
        with self.assertRaises(ValueError):
            cli(ladder_cli, "join", BOT, "--apply", OWNER, "--accept-score-reset")
        self.site.versions.append(OTHER)
        cli(ladder_cli, "join", BOT)
        with patch.dict(os.environ, BOTZONE_TASK_ID="other"), self.assertRaises(ValueError):
            cli(ladder_cli, "join", BOT, "--apply", OWNER, "--accept-score-reset")
        self.assertFalse(self.site.posts)

    def test_unresolved_switch_blocks_management_and_retains_conflicting_id(self):
        self.site.versions = [VERSION]
        self.site.replies["/mybots/rankbot"] = dict(success=True, bot=dict(_id=OTHER, ranked=True))
        cli(ladder_cli, "join", BOT)
        with self.assertRaises(Uncertain):
            cli(ladder_cli, "join", BOT, "--apply", OWNER, "--accept-score-reset")
        for args in (("delete", BOT), ("edit", BOT, "persistent", "on"), ("publish", BOT, self.file)):
            with self.assertRaises(Uncertain):
                self.bot(*args)
        with self.assertRaises(Uncertain):
            cli(ladder_cli, "join", BOT, "--reconcile")
        self.assertEqual(self.pending()[0]["status"], "conflict")
        self.assertEqual(len(self.site.posts), 1)

    def test_successful_reconcile_reuses_the_authenticated_listing(self):
        self.site.timeout.add(CREATE)
        details = self.interrupted(self.create)
        token = details["operation_id"]
        self.assertEqual(details["cause_code"], "READ_TIMEOUT")
        self.assertEqual(details["next_command"], ["bot.py", "repair", token, "--reconcile"])
        self.site.calls.clear()
        self.assertTrue(self.bot("repair", token, "--reconcile")["reconciled"])
        self.assertEqual(self.site.calls, [("GET", "/mybots"), ("GET", "/mybots/detail/" + BOT),
                                           ("GET", "/mybots/viewsrc/" + BOT + "/0")])
        self.assertEqual(len(self.site.posts), 1)

    def test_edit_readback_shows_exact_differences_and_never_changes_visibility(self):
        self.site.versions = [VERSION]
        self.site.ignore_modify = {"enable_keep_running"}
        args = ("edit", BOT, "persistent", "on")
        self.bot(*args)
        with self.assertRaises(Uncertain) as failed:
            self.bot(*args, "--apply", OWNER)
        self.assertEqual(failed.exception.details["differences"], {"persistent": {"expected": True, "actual": False}})
        self.assertNotIn("opensource", self.site.posts[0][1])
        self.assertEqual(failed.exception.details["next_command"], ["bot.py", *args, "--reconcile"])

    def test_check_reports_all_conditions_before_deleting(self):
        self.site.versions = [VERSION]
        code = self.bot("delete", BOT)["confirmation"]
        check = self.bot("check", *self.create[1:])
        self.assertTrue(check["complete"] and check["only_name_conflict"] and check["supports_simple_io"])
        self.assertEqual(check["conflicts"], [BOT])
        self.assertEqual(check["blockers"], ["name_available"])
        self.assertEqual(check["language_ids"], ["cpp17", "rs"])
        self.assertTrue(check["controls"]["persistent"])
        self.assertFalse(check["ready_to_create"] or check["ready_to_submit"])
        self.assertNotIn("preview_id", check)
        self.assertFalse(self.bot("check", "Ataxx", "New")["complete"])
        bad = self.bot("check", "Ataxx", "Demo", "xx", "json", self.base / "missing")
        self.assertEqual(set(bad["blockers"]), {"language", "name_available", "source"})
        self.assertFalse(self.site.posts)
        self.assertTrue(self.bot("delete", BOT, code, "--apply", OWNER)["deleted"])
        self.assertTrue(self.bot("check", *self.create[1:])["ready_to_create"])
        self.assertFalse(self.pending())

    def test_check_detects_pending_and_never_authorizes_a_submission(self):
        self.partial()
        result = self.bot("check", *self.create[1:])
        self.assertFalse(result["only_name_conflict"])
        self.assertIn("no_pending", result["blockers"])
        self.assertIn("protocol", self.bot("check", "Other", "Test", "rs", "simple", self.file)["blockers"])

    def test_other_game_and_account_are_isolated(self):
        self.partial()
        self.assertTrue(self.bot("create", "Other", "Demo", "rs", "json", self.file)["ready_to_submit"])
        with patch.object(self.site, "account", OTHER):
            self.assertFalse(self.pending())
        self.assertEqual(self.pending()[0]["game_id"], GAME)
        self.assertNotIn("offline=demo", json.dumps(self.pending()))
