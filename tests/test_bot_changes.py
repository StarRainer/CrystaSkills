'''Offline Bot management flows using a fake owner page and intercepted HTTP requests.'''

import io
import json
import unittest
from html import escape
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs

from cli_helpers import BOT, GAME, MID, VER, cli, skill
from _botzone import bot_changes, forms, session, versions
from _botzone.session import Uncertain

bot_cli = skill("bot")

OTHER = "e" * 24
NEXT = "f" * 24
APPLY = ("--apply", MID)
OPEN = ("edit", BOT, "visibility", "public")
DELETE = ("delete", BOT)
DESCRIPTION = ("edit", BOT, "description", "新简介 & <demo>")
MODIFY = "/mybots/modify"
REMOVE = "/mybots/delete"


def flag(value):
    return str(value).lower()


class BotChanges(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.client = session.Session("offline=fixture")
        self.stub(session, "Session", return_value=self.client)
        self.stub(session, "location", return_value=self.root / "session")
        self.stub(bot_changes.session, "credentials", side_effect=AssertionError("unexpected real login"))
        from _botzone import ladder_state
        self.stub(ladder_state, "temporary_profile", return_value=False)
        self.stub(self.client, "fetch", side_effect=self.request)
        self.stub(versions, "page", side_effect=self.detail)
        self.account = self.author = MID
        self.listed = True
        self.identifier = BOT
        self.latest = VER
        self.ranked = True
        self.description = "original"
        self.persistent = self.simple = True
        self.public = False
        self.html_filter = self.json_filter = lambda x: x
        self.reply = {"success": True}
        self.posts = []
        path = Path(__file__).parent / "fixtures/bot_switches.json"
        self.wire_cases = json.loads(path.read_text(encoding="utf8"))["cases"]
        self.skip_write = False
        self.timeout = False

    def stub(self, obj, attr, **kwargs):
        stub = patch.object(obj, attr, **kwargs)
        self.addCleanup(stub.stop)
        return stub.start()

    def html(self):
        row = f'''<li><a class="botlistitem" data-botid="{self.identifier}" data-gameid="{GAME}"
            data-ext="cpp17" data-opensrc="{flag(self.public)}" data-simpleio="{flag(self.simple)}"
            data-enablekeeprunning="{flag(self.persistent)}"><h4>Demo</h4>
            <p class="botdesc">{escape(self.description)}</p><p class="botversion"><span>1</span></p></a>
            <a name="btnRemoveBot"></a></li>''' if self.listed else ""
        return self.html_filter(f'''<a href="/user/{self.account}">owner</a><div id="games">{row}</div>
            <form id="frmCreateBot"><select name="game">
            <option value="{GAME}" data-enable-simpleio="true">Ataxx</option></select></form>
            <form id="frmModifyBot"><input type="hidden" name="botid"><input name="name" disabled>
            <textarea name="description"></textarea><input type="checkbox" name="enable_keep_running">
            <input type="checkbox" name="simpleio" disabled><input type="checkbox" name="opensource"></form>''')

    def detail(self, path):
        self.assertEqual(path, "/mybots/detail/" + self.identifier)
        bot = dict(_id=self.identifier, game=dict(_id=GAME, name="Ataxx"), user=dict(_id=self.author, name="owner"),
                   name="Demo", desc=self.description, extension="cpp17", opensource=self.public,
                   enable_keep_running=self.persistent, simpleio=self.simple, deleted=not self.listed,
                   ranked=self.ranked, score=42, versions=[dict(_id=NEXT), dict(_id=self.latest, disabled=False)])
        return json.dumps({"success": True, "bot": self.json_filter(bot)})

    def request(self, path, **kwargs):
        if "data" not in kwargs:
            self.assertEqual(path, "/mybots")
            return self.html().encode(), {}
        fields = parse_qs(kwargs["data"].decode(), keep_blank_values=True, strict_parsing=True)
        self.posts.append((path, fields))
        self.assertEqual(fields["botid"], [self.identifier])
        self.assertIn(path, (MODIFY, REMOVE))
        if not self.skip_write:
            if path == REMOVE:
                self.listed = False
            else:
                self.description, = fields["description"]
                # A successful reply is independent of which checkbox values the site accepted.
                self.public = fields.get("opensource") == ["true"]
                self.persistent = fields.get("enable_keep_running") == ["true"]
                self.simple = fields.get("simpleio") == ["true"]
        if self.timeout:
            raise Uncertain("offline timeout")
        return json.dumps(self.reply).encode(), {}

    def invoke(self, *args):
        return cli(bot_cli, *args)

    def denied(self, *args):
        count = len(self.posts)
        with self.assertRaises(ValueError):
            self.invoke(*args)
        self.assertEqual(len(self.posts), count)

    def test_edit_preserves_every_other_checkbox_combination(self):
        for opened, running, simple in product((False, True), repeat=3):
            with self.subTest(opened=opened, running=running, simple=simple):
                self.public, self.persistent, self.simple = opened, running, simple
                self.description = "original"
                preview = self.invoke(*DESCRIPTION)
                self.assertTrue(preview["dry_run"])
                self.assertEqual(preview["confirmation_required"], opened)
                extra = [preview["confirmation"]] if opened else []
                if opened:
                    self.denied(*DESCRIPTION, *APPLY)
                else:
                    self.assertNotIn("confirmation", preview)
                self.assertEqual(preview["settings"]["description"], "original")
                self.assertEqual(preview["after"]["description"], DESCRIPTION[-1])
                result = self.invoke(*DESCRIPTION, *extra, *APPLY)
                self.assertEqual(result["settings"], preview["after"])
                endpoint, fields = self.posts[-1]
                self.assertEqual(endpoint, MODIFY)
                expected = {"botid": [BOT], "description": [DESCRIPTION[-1]]}
                flags = f"{int(simple)}{int(running)}{int(opened)}"
                expected.update({key: [value] for key, value in self.wire_cases[flags].items()})
                self.assertEqual(fields, expected)
        self.assertEqual(len(self.posts), 8)

    def test_success_with_ignored_edit_does_not_clear_pending(self):
        self.skip_write = True
        args = ("edit", BOT, "persistent", "off")
        self.invoke(*args)
        self.denied(*args, "--reconcile")
        with self.assertRaises(Uncertain):
            self.invoke(*args, *APPLY)
        self.denied(*args, "--reconcile")
        self.denied(*args, *APPLY)
        self.assertEqual(len(self.posts), 1)
        self.assertNotIn("opensource", self.posts[0][1])

    def test_runtime_and_protocol_do_not_open_source(self):
        for field, value in (("persistent", "off"), ("persistent", "on"),
                             ("protocol", "json"), ("protocol", "simple")):
            args = ("edit", BOT, field, value)
            self.assertIn("all versions", self.invoke(*args)["warning"])
            self.assertTrue(self.invoke(*args, *APPLY)["changed"])
            self.assertNotIn("opensource", self.posts[-1][1])
            self.assertFalse(self.public)

    def test_public_transition_requires_separate_confirmation_and_rechecks(self):
        self.denied(*OPEN, "public-guessed", *APPLY)
        preview = self.invoke(*OPEN)
        self.assertTrue(preview["confirmation_required"])
        self.assertFalse(preview["settings"]["open_source"])
        self.assertTrue(preview["after"]["open_source"])
        code = preview["confirmation"]
        self.denied(*OPEN, *APPLY)
        self.denied(*OPEN, "wrong", *APPLY)
        self.denied(*OPEN, code)
        self.denied(*DELETE, code, *APPLY)
        self.denied(*DESCRIPTION, code, *APPLY)
        code = self.invoke(*OPEN)["confirmation"]
        self.assertTrue(self.invoke(*OPEN, code, *APPLY)["settings"]["open_source"])
        self.assertEqual(self.posts[0][1]["opensource"], ["true"])
        self.denied(*OPEN, code, *APPLY)
        private = ("edit", BOT, "visibility", "private")
        self.assertFalse(self.invoke(*private)["confirmation_required"])
        self.assertFalse(self.invoke(*private, *APPLY)["settings"]["open_source"])
        self.assertNotIn("opensource", self.posts[-1][1])

    def test_unchanged_settings_never_post(self):
        self.assertFalse(self.invoke("edit", BOT, "persistent", "on")["change_required"])
        self.assertFalse(self.invoke("edit", BOT, "persistent", "on", *APPLY)["changed"])
        self.assertEqual(self.posts, [])

    def test_delete_identifies_the_whole_bot_and_sends_only_the_id(self):
        plan = self.invoke(*DELETE)
        self.assertTrue(plan["dry_run"] and plan["confirmation_required"] and plan["ranked"])
        self.assertEqual((plan["name"], plan["game"], plan["account_id"]), ("Demo", "Ataxx", MID))
        self.assertEqual((plan["version_count"], plan["version_id"]), (2, VER))
        self.assertFalse(plan["settings"]["open_source"])
        self.assertEqual(self.posts, [])
        code = plan["confirmation"]
        self.denied(*DELETE, *APPLY)
        self.denied(*DELETE, "bad", *APPLY)
        self.denied(*DELETE, code)
        self.denied(*OPEN, code, *APPLY)
        self.assertTrue(self.invoke(*DELETE, code, *APPLY)["removed_from_list"])
        self.assertEqual(self.posts, [(REMOVE, {"botid": [BOT]})])
        self.denied(*DELETE, code, *APPLY)

    def test_confirmation_bound_to_account_bot_and_action(self):
        for args in (DELETE, OPEN):
            code = self.invoke(*args)["confirmation"]
            self.denied(*args, code, "--apply", OTHER)
            self.account = OTHER
            self.denied(*args, code, *APPLY)
            self.account = MID
            self.author = OTHER
            self.denied(*args, code, *APPLY)
            self.author = MID
            self.identifier = OTHER
            changed = (args[0], OTHER, *args[2:])
            self.invoke(*changed)
            self.denied(*changed, code, *APPLY)
            self.denied(*args, code, *APPLY)
            self.identifier = BOT
            self.invoke(*DESCRIPTION)
            self.denied(*args, code, *APPLY)
        self.assertEqual(self.posts, [])

    def test_confirmation_expires_and_a_new_preview_invalidates_old_codes(self):
        for args in (DELETE, OPEN):
            old = self.invoke(*args)["confirmation"]
            plan = self.invoke(*args)
            self.denied(*args, old, *APPLY)
            with patch.object(bot_changes.time, "time", return_value=plan["expires_at"] + 1):
                self.denied(*args, plan["confirmation"], *APPLY)

    def test_drift_stops_delete_open_and_regular_edits(self):
        for args in (DELETE, OPEN, DESCRIPTION):
            for attr, value in (("latest", OTHER), ("ranked", False), ("public", True),
                                ("persistent", False), ("simple", False), ("description", "changed")):
                with self.subTest(action=args[0], field=attr):
                    plan = self.invoke(*args)
                    code = [plan["confirmation"]] if plan["confirmation_required"] else []
                    with patch.object(self, attr, value):
                        self.denied(*args, *code, *APPLY)
        self.assertEqual(self.posts, [])

    def test_ambiguous_or_incomplete_owner_page_stops_before_write(self):
        for args in (DESCRIPTION, DELETE, OPEN):
            for old, new in [('data-opensrc="false"', 'data-opensrc="true"'),
                             ('data-opensrc="false"', ''), ('data-simpleio="true"', ''),
                             ('data-enablekeeprunning="true"', 'data-enablekeeprunning="false"'),
                             ("Demo", "Other"), (GAME, OTHER), ("<span>1", "<span>0")]:
                plan = self.invoke(*args)
                code = [plan["confirmation"]] if plan["confirmation_required"] else []
                with patch.object(self, "html_filter", lambda text: text.replace(old, new)):
                    self.denied(*args, *code, *APPLY)
            plan = self.invoke(*args)
            code = [plan["confirmation"]] if plan["confirmation_required"] else []
            with patch.object(self, "json_filter", lambda bot: dict(bot, opensource="false")):
                self.denied(*args, *code, *APPLY)
        self.html_filter = lambda s: s.replace('name="opensource"', 'name="other"').replace("btnRemoveBot", "other")
        self.denied(*DESCRIPTION)
        self.denied(*DELETE)

    def test_missing_simple_protocol_support_and_invalid_values(self):
        self.simple = False
        self.html_filter = lambda s: s.replace('data-enable-simpleio="true"', 'data-enable-simpleio="false"')
        for field, value in (("protocol", "simple"), ("protocol", "guess"), ("visibility", "yes"),
                             ("persistent", "True"), ("description", "  "), ("description", "x" * 101)):
            self.denied("edit", BOT, field, value)
        self.denied(*DESCRIPTION, *APPLY)

    def test_cli_rejects_unsafe_forms(self):
        for args in [("delete", "Demo"), ("delete", BOT, "--app", MID), (*OPEN, *APPLY, *APPLY),
                     (*DELETE, *APPLY, "--reconcile"), (*DELETE, "--apply"), ("edit", BOT, "name", "Demo"),
                     (*DESCRIPTION, "--public"), ("delete", BOT, "--version", "1")]:
            with self.subTest(args=args), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                self.invoke(*args)
        self.assertFalse(self.posts)

    def test_lost_delete_response_prevents_reissue_and_other_writes(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.timeout = True
        with self.assertRaises(Uncertain):
            self.invoke(*DELETE, code, *APPLY)
        self.denied(*DELETE, code, *APPLY)
        self.denied(*DESCRIPTION)
        self.denied(*DESCRIPTION, "--reconcile")
        self.denied("publish", BOT, "missing.cpp", "--reconcile")
        self.assertTrue(self.invoke(*DELETE, "--reconcile")["removed_from_list"])
        self.denied(*DELETE, "--reconcile")
        self.assertEqual(len(self.posts), 1)

    def test_interrupted_edit_only_reconciles_exact_action(self):
        code = self.invoke(*OPEN)["confirmation"]
        self.timeout = True
        with self.assertRaises(Uncertain):
            self.invoke(*OPEN, code, *APPLY)
        self.denied(*OPEN, code, *APPLY)
        self.denied(*DESCRIPTION, "--reconcile")
        self.denied(*DELETE)
        self.denied(*DELETE, "--reconcile")
        self.assertTrue(self.invoke(*OPEN, "--reconcile")["settings"]["open_source"])
        self.assertEqual(len(self.posts), 1)

    def test_unverified_delete_blocks_replay(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.skip_write = True
        with self.assertRaises(Uncertain):
            self.invoke(*DELETE, code, *APPLY)
        self.denied(*DELETE, "--reconcile")
        self.denied(*DELETE, code, *APPLY)
        self.assertEqual(len(self.posts), 1)

    def assert_pending_evidence(self, args, status, code, *authorization):
        for tail in ((*authorization, *APPLY), ("--reconcile",)):
            with self.assertRaises(Uncertain) as stopped:
                self.invoke(*args, *tail)
            result = stopped.exception.details
            with patch.dict("os.environ", WT_SESSION="peer"):
                saved, = self.invoke("pending")["operations"]
            for item in (result, saved):
                self.assertEqual((item["status"], item["error_code"]), (status, code))
                self.assertEqual(item["next_command"], ["bot.py", *args, "--reconcile"])
            self.assertEqual(saved.get("differences"), result.get("differences"))
        self.assertEqual(len(self.posts), 1)
        return saved

    def test_closed_edit_preserves_the_visibility_warning_across_terminals(self):
        self.invoke(*DESCRIPTION)
        self.reply["bot"] = {"opensource": True}
        self.assert_pending_evidence(DESCRIPTION, "conflict", "VISIBILITY_CONFLICT")
        self.assertFalse(self.public)

    def test_handoff_after_interrupt_between_receipt_and_verification(self):
        self.invoke(*DESCRIPTION)
        self.reply["bot"] = {"opensource": True}
        with patch.object(bot_changes, "conflict", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.invoke(*DESCRIPTION, *APPLY)
        saved, = self.invoke("pending")["operations"]
        self.assertEqual((saved["status"], saved["error_code"]), ("conflict", "VISIBILITY_CONFLICT"))
        self.assertFalse(saved["repairable"])
        self.assertEqual(len(self.posts), 1)

    def test_public_detail_takes_priority_over_a_stale_private_list(self):
        self.invoke(*DESCRIPTION)
        self.json_filter = lambda bot: dict(bot, opensource=True) if self.posts else bot
        item = self.assert_pending_evidence(DESCRIPTION, "conflict", "VISIBILITY_CONFLICT")
        self.assertEqual(item["differences"]["open_source"], {"actual": True, "expected": False})

    def test_recovery_command_treats_a_description_as_data(self):
        for text in (" --help", " --draft"):
            with self.subTest(text=text):
                args = ("edit", BOT, "description", text)
                self.invoke(*args)
                self.timeout = True
                with self.assertRaises(Uncertain):
                    self.invoke(*args, *APPLY)
                saved, = self.invoke("pending")["operations"]
                verified = self.invoke(*saved["next_command"][1:])
                self.assertTrue(verified["reconciled"])
                self.assertEqual(verified["settings"]["description"], text.strip())
        self.assertEqual(len(self.posts), 2)

    def test_failed_reread_distinguishes_old_differences_from_live_results(self):
        args = ("edit", BOT, "persistent", "off")
        self.invoke(*args)
        self.skip_write = True
        with self.assertRaises(Uncertain) as first:
            self.invoke(*args, *APPLY)
        with patch.object(versions, "page", side_effect=TimeoutError()), self.assertRaises(Uncertain) as lost:
            self.invoke(*args, "--reconcile")
        saved, = self.invoke("pending")["operations"]
        for item in (lost.exception.details, saved):
            self.assertNotIn("differences", item)
            self.assertNotIn("settings_verified", item)
            self.assertEqual(item["previous_differences"], first.exception.details["differences"])
            self.assertFalse(item["repairable"])
        self.assertEqual(len(self.posts), 1)

    def test_ignored_setting_is_visible_to_pending_and_reconcile(self):
        args = ("edit", BOT, "persistent", "off")
        self.invoke(*args)
        self.skip_write = True
        item = self.assert_pending_evidence(args, "partial", "SETTINGS_MISMATCH")
        self.assertEqual(item["differences"], {"persistent": {"actual": True, "expected": False}})
        self.assertFalse(item["settings_verified"] or item["repairable"])

    def test_delete_receipt_conflict_never_becomes_an_unknown_write(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.reply["botid"] = OTHER
        self.assert_pending_evidence(DELETE, "conflict", "TARGET_CONFLICT", code)

    def test_conflicting_response_id_is_not_success(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.reply["botid"] = OTHER
        with self.assertRaises(Uncertain):
            self.invoke(*DELETE, code, *APPLY)
        self.denied(*DELETE, "--reconcile")
        self.assertEqual(len(self.posts), 1)

    def test_rejected_request_consumes_confirmation(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.skip_write = True
        self.reply = {"success": False, "message": "internal"}
        with self.assertRaises(forms.Rejected):
            self.invoke(*DELETE, code, *APPLY)
        self.denied(*DELETE, code, *APPLY)
        self.assertEqual(len(self.posts), 1)

    def test_any_post_that_keeps_public_checked_requires_consent(self):
        self.public = True
        for field, value in (("description", "changed"), ("protocol", "json"), ("persistent", "off")):
            args = ("edit", BOT, field, value)
            preview = self.invoke(*args)
            self.assertIn("keeps the source public", preview["warning"])
            if field != "description":
                self.assertIn("all versions. Submitting", preview["warning"])
            self.assertTrue(preview["confirmation_required"])
            self.denied(*args, *APPLY)
            self.denied(*args, "public-invalid", *APPLY)
            self.assertEqual(self.posts, [])

    def test_last_moment_change_or_observed_drift_invalidates_confirmation(self):
        for args in (DELETE, OPEN):
            code = self.invoke(*args)["confirmation"]
            def edit_between_checks(bot):
                self.description = "changed"
                return bot
            with patch.object(self, "json_filter", edit_between_checks):
                self.denied(*args, code, *APPLY)
            self.description = "original"
            self.denied(*args, code, *APPLY)
            code = self.invoke(*args)["confirmation"]
            self.latest = OTHER
            self.denied(*args, code, *APPLY)
            self.latest = VER
            self.denied(*args, code, *APPLY)

    def test_delete_checks_all_version_ids_and_disabled_state(self):
        for idx, change in ((0, {"_id": OTHER}), (1, {"disabled": True})):
            code = self.invoke(*DELETE)["confirmation"]
            def drift(bot):
                bot["versions"][idx].update(change)
                return bot
            with patch.object(self, "json_filter", drift):
                self.denied(*DELETE, code, *APPLY)

    def test_delete_requires_target_control_and_unambiguous_rows(self):
        neighbor = (f'<li><a class="botlistitem" data-botid="{OTHER}" data-gameid="{GAME}">'
                    '<h4>Neighbor</h4></a><a name="btnRemoveBot"></a></li>')
        for html_filter in (lambda s: s.replace('name="btnRemoveBot"', 'name="btnRemoveBot" disabled') + neighbor,
                            lambda s: s.replace('name="btnRemoveBot"', 'name="btnRemoveBot" class="disabled"') + neighbor,
                            lambda s: s + neighbor.replace("Neighbor", "Demo"),
                            lambda s: s + neighbor.replace(OTHER, BOT)):
            code = self.invoke(*DELETE)["confirmation"]
            with patch.object(self, "html_filter", html_filter):
                self.denied(*DELETE, code, *APPLY)

    def test_partial_list_or_live_detail_cannot_confirm_removal(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.skip_write = self.timeout = True
        with self.assertRaises(Uncertain):
            self.invoke(*DELETE, code, *APPLY)
        neighbor = (f'<a class="botlistitem" data-botid="{OTHER}" data-gameid="{GAME}">'
                    '<h4>Neighbor</h4></a>')
        self.html_filter = lambda s: s.replace("botlistitem", "botlistitemNew") + neighbor
        self.denied(*DELETE, "--reconcile")
        self.listed = False
        self.json_filter = lambda bot: dict(bot, deleted=False)
        self.denied(*DELETE, "--reconcile")
        self.denied(*DELETE, code, *APPLY)
        self.assertEqual(len(self.posts), 1)
        self.json_filter = lambda bot: bot
        self.assertTrue(self.invoke(*DELETE, "--reconcile")["removed_from_list"])

    def test_failed_repreview_invalidates_codes_even_if_metadata_recovers(self):
        for args, opened in ((DELETE, False), (OPEN, False), (DESCRIPTION, True)):
            self.public = opened
            code = self.invoke(*args)["confirmation"]
            with patch.object(self, "html_filter", lambda s: s.replace('data-opensrc=', 'missing=')):
                self.denied(*args)
            self.denied(*args, code, *APPLY)
        self.assertEqual(self.posts, [])

    def test_missing_target_and_generic_detail_error_is_still_uncertain(self):
        code = self.invoke(*DELETE)["confirmation"]
        self.timeout = True
        with self.assertRaises(Uncertain):
            self.invoke(*DELETE, code, *APPLY)
        with patch.object(versions, "page", return_value='{"success":false,"message":"temporary error"}'):
            self.denied(*DELETE, "--reconcile")
            self.denied(*DELETE)
            self.denied(*DELETE, code, *APPLY)
        self.assertTrue(self.invoke(*DELETE, "--reconcile")["deleted"])
        self.assertEqual(len(self.posts), 1)
