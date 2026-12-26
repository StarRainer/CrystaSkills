"""Offline checks for Botzone's non-idempotent ladder endpoint."""

import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cli_helpers import BOT, GAME, MID, VER, cli, skill
from _botzone import ladder_control as control, ladder_state, session
from _botzone.forms import Rejected
from _botzone.session import Uncertain

ladder = skill("ladder")
ITEM = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Demo</h4></a>'
APPLY = ("--apply", MID, "--accept-score-reset")


def live(ranked, **changes):
    row = dict(bot_id=BOT, name="Demo", game="Amazons", game_id=GAME, author_id=MID,
               version_id=VER, version=3, disabled=False, simple_io=True, persistent=False, open_source=False,
               ranked=ranked, latest_on_ladder=ranked,
               rank=5 if ranked else None, score=1024, ranked_version_id=VER if ranked else None)
    return {**row, **changes}


class LadderControl(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        ctx = patch.object(session, "location", return_value=self.base / "session")
        ctx.start()
        self.addCleanup(ctx.stop)
        ctx = patch.object(ladder_state, "directory", return_value=self.base)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.client = Mock()
        self.client.require.return_value = ITEM
        self.client.html.return_value = ITEM
        self.client.identity.return_value = {"account_id": MID}
        for key, val in (("Session", self.client), ("status", live(False)), ("public_bot", live(False))):
            ctx = patch.object(control, key, return_value=val)
            setattr(self, key, ctx.start())
            self.addCleanup(ctx.stop)

    def test_anonymous_status_and_removed_options(self):
        with patch.object(ladder.leaderboard, "status", return_value=live(True, latest_on_ladder=False)):
            self.assertFalse(cli(ladder, "status", BOT)["latest_on_ladder"])
        with patch("sys.stderr", io.StringIO()):
            for args in [("status", BOT, VER), ("join", BOT, "--apply"), ("leave", BOT, "--author-id", MID),
                         ("join", BOT, "--version-id", VER), ("join", BOT, *APPLY, "--apply", VER),
                         ("leave", BOT, *APPLY, "--reconcile"), ("join", BOT, "--dry-run"), ("leave", BOT, "--dry-run")]:
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    cli(ladder, *args)
        self.Session.assert_not_called()

    def test_previews_and_noop_never_toggle(self):
        for action, ranked in (("join", True), ("leave", False)):
            self.status.return_value = live(ranked)
            self.assertFalse(cli(ladder, action, BOT)["change_required"])
            self.assertFalse(cli(ladder, action, BOT, "--apply", MID)["changed"])
            self.status.return_value = live(not ranked)
            preview = cli(ladder, action, BOT)
            self.assertEqual(preview["account_id"], MID)
            self.assertTrue(preview["score_reset_risk"] and preview["dry_run"])
            with self.assertRaisesRegex(ValueError, "Preview again before applying with --accept-score-reset"):
                cli(ladder, action, BOT, "--apply", MID)
        self.client.fetch.assert_not_called()

    def test_no_preview_wrong_operation_or_wrong_account(self):
        with self.assertRaises(ValueError):
            cli(ladder, "join", BOT, *APPLY)
        cli(ladder, "join", BOT)
        for args in (("leave", BOT, *APPLY), ("join", BOT, "--apply", GAME, "--accept-score-reset"),
                     ("join", BOT, "--accept-score-reset"), ("join", GAME, *APPLY)):
            with self.assertRaises(ValueError):
                cli(ladder, *args)
        self.client.fetch.assert_not_called()

    def test_version_ownership_disabled_and_replacement(self):
        for row in (live(False, author_id=GAME), live(False, version_id=BOT), live(False, disabled=True),
                    live(True, latest_on_ladder=False, ranked_version_id=MID)):
            self.status.return_value = live(False)
            cli(ladder, "join", BOT)
            self.status.return_value = row
            with self.assertRaises(ValueError):
                cli(ladder, "join", BOT, *APPLY)
            self.status.return_value = live(False)
            with self.assertRaises(ValueError):
                cli(ladder, "join", BOT, *APPLY)
        self.client.html.return_value = ITEM.replace(BOT, MID)
        with self.assertRaises(ValueError):
            cli(ladder, "join", BOT)
        self.client.html.return_value += ITEM
        self.public_bot.return_value = live(True, bot_id=MID)
        with self.assertRaisesRegex(ValueError, "another Bot"):
            cli(ladder, "join", BOT)
        self.client.fetch.assert_not_called()

    def test_overlapping_previews_cannot_rebind_version(self):
        cli(ladder, "join", BOT)
        self.status.return_value = live(False, version=4, version_id=GAME)
        with self.assertRaisesRegex(ValueError, "previous preview is invalid"):
            cli(ladder, "join", BOT)
        with self.assertRaises(ValueError):
            cli(ladder, "join", BOT, *APPLY)
        cli(ladder, "join", BOT)
        self.status.return_value = live(False)
        with self.assertRaisesRegex(ValueError, "previous preview is invalid"):
            cli(ladder, "leave", BOT)
        with self.assertRaises(ValueError):
            cli(ladder, "join", BOT, *APPLY)
        self.client.fetch.assert_not_called()

    def test_conflicting_bot_write_blocks_ladder_change(self):
        cli(ladder, "join", BOT)
        folder = ladder_state.bot_directory(MID)
        with ladder_state.exclusive(folder), self.assertRaises(ValueError):
            cli(ladder, "join", BOT, *APPLY)
        plan = dict(live(False), account_id=MID, action="publish", description="Demo", language="rs",
                    base_version_id=VER, expected_version=4, sha256="a" * 64, bytes=100)
        control.save_pending(folder / (BOT + ".json"), plan, operation_id="release-" + VER)
        with self.assertRaisesRegex(Uncertain, "bot.py"):
            cli(ladder, "join", BOT, *APPLY)
        self.client.fetch.assert_not_called()

    def test_private_game_or_version_drift_stops_apply(self):
        for listing in (ITEM.replace(GAME, VER), ITEM.replace("</a>", '<span itemprop="version">4</span></a>')):
            cli(ladder, "join", BOT)
            self.client.require.return_value = listing
            with self.assertRaises(ValueError):
                cli(ladder, "join", BOT, *APPLY)
        self.client.fetch.assert_not_called()

    def test_state_change_before_post(self):
        cli(ladder, "join", BOT)
        self.status.side_effect = [live(False), live(True)]
        with self.assertRaisesRegex(ValueError, "changed"):
            cli(ladder, "join", BOT, *APPLY)
        self.client.fetch.assert_not_called()

    def test_unrecognized_switch_never_confirms_or_toggles(self):
        path = self.base / "switch.json"
        plan = dict(live(False), account_id=MID, action="join")
        del plan["open_source"]
        control.save_pending(path, plan)
        original = path.read_bytes()
        self.status.return_value = live(True, open_source=True)
        for args in (("--reconcile",), APPLY):
            with self.assertRaises(Uncertain) as error:
                cli(ladder, "join", BOT, *args)
            self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
            self.assertEqual(path.read_bytes(), original)
        self.client.fetch.assert_not_called()

    def test_conflicting_initial_rank_cannot_confirm_a_switch(self):
        path = self.base / "switch.json"
        for action in ("join", "leave"):
            self.status.return_value = live(action == "join")
            for field in ("ranked", "ranked_version_id"):
                for missing in (True, False):
                    plan = dict(live(action == "leave"), account_id=MID, action=action)
                    if missing:
                        del plan[field]
                    else:
                        plan[field] = self.status.return_value[field]
                    control.save_pending(path, plan)
                    original = path.read_bytes()
                    with self.assertRaises(Uncertain) as error:
                        cli(ladder, action, BOT, "--reconcile")
                    self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
                    self.assertEqual(path.read_bytes(), original)
        self.client.fetch.assert_not_called()

    def test_broken_target_id_cannot_clear_a_switch(self):
        path = self.base / "switch.json"
        for key in ("bot_id", "game_id", "version_id"):
            plan = dict(live(False), account_id=MID, action="join")
            plan[key] = "?"
            control.save_pending(path, plan)
            original = path.read_bytes()
            with self.subTest(field=key), self.assertRaises(Uncertain) as error:
                cli(ladder, "join", BOT, "--reconcile")
            self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
            self.assertEqual(path.read_bytes(), original)
        self.client.fetch.assert_not_called()

    def test_post_once_and_read_back_each_direction(self):
        for action, desired in (("join", True), ("leave", False)):
            self.status.side_effect = [live(not desired)] * 3 + [live(desired)]
            self.client.fetch.return_value = (json.dumps(dict(success=True, bot=live(desired))).encode(), {})
            cli(ladder, action, BOT)
            value = cli(ladder, action, BOT, *APPLY)
            self.assertEqual(value["ranked"], desired)
            self.assertTrue(value["changed"])
            with self.assertRaises(ValueError):
                cli(ladder, action, BOT, *APPLY)
            self.client.fetch.assert_called_once_with("/mybots/rankbot", data=("botid=" + BOT).encode())
            self.client.fetch.reset_mock()

    def test_settings_drift_after_join_blocks_confirmation_even_on_the_same_version(self):
        expected = dict(persistent=True, simple_io=True, open_source=False)
        self.status.return_value = live(False, **expected)
        cli(ladder, "join", BOT)
        self.client.fetch.return_value = (b'{"success":true,"bot":{"ranked":true}}', {})
        self.status.side_effect = [live(False, **expected)] * 2 + [live(True, **dict(expected, persistent=False))]
        with self.assertRaises(Uncertain):
            cli(ladder, "join", BOT, *APPLY)
        self.status.side_effect = None
        for key in expected:
            self.status.return_value = live(True, **{**expected, key: not expected[key]})
            with self.assertRaises(Uncertain):
                cli(ladder, "join", BOT, "--reconcile")
        self.status.return_value = live(True, **expected)
        self.assertTrue(cli(ladder, "join", BOT, "--reconcile")["reconciled"])
        self.client.fetch.assert_called_once()

    def test_timeout_or_stale_readback_never_retries(self):
        for response in (Uncertain(), (b'{"success":true,"bot":{"ranked":true}}', {})):
            self.status.return_value = live(False)
            cli(ladder, "join", BOT)
            self.client.fetch.side_effect = [response]
            with self.assertRaises(Uncertain) as error:
                cli(ladder, "join", BOT, *APPLY)
            command = ["ladder.py", "join", BOT, "--reconcile"]
            self.assertEqual(error.exception.details["next_command"], command)
            self.assertIn(" ".join(command), str(error.exception))
            for args in [("join", BOT, *APPLY), ("leave", BOT), ("join", BOT, "--reconcile"),
                         ("leave", BOT, "--reconcile")]:
                with self.assertRaises(Uncertain):
                    cli(ladder, *args)
            self.status.return_value = live(True)
            self.assertTrue(cli(ladder, "join", BOT, "--reconcile")["reconciled"])
            self.client.fetch.assert_called_once()
            self.client.fetch.reset_mock()

    def test_explicit_rejection_and_simultaneous_join(self):
        def simultaneous(*args, **kwargs):
            with self.assertRaises(ValueError):
                cli(ladder, "join", BOT, *APPLY)
            return b'{"success":false}', {}

        self.client.fetch.side_effect = simultaneous
        cli(ladder, "join", BOT)
        with self.assertRaises(Rejected):
            cli(ladder, "join", BOT, *APPLY)
        self.client.fetch.assert_called_once()
        self.assertTrue(cli(ladder, "join", BOT)["dry_run"])

    def test_history_only_returns_verified_links(self):
        args = ("history", BOT)
        data = dict(success=True, bot=dict(_id=BOT, user=dict(_id=MID)))
        row = f'<tr><td>private</td><td><a href="/match/{GAME}">link</a></td></tr>'
        for table in (None, "<tr>broken</tr>", row.replace("/match/", "https://example.invalid/match/"),
                      row.replace("link", f'<a href="/match/{VER}">second</a>')):
            self.client.fetch.return_value = (json.dumps(dict(data, table=table)).encode(), {})
            with self.assertRaises(ValueError):
                cli(ladder, *args)
        self.client.fetch.return_value = (json.dumps(dict(data, table=row * 2)).encode(), {})
        result = cli(ladder, *args)
        self.assertEqual(result["match_ids"], [GAME])
        self.assertIsNone(result["matches"][0]["result"])
        self.assertNotIn("private", json.dumps(result))
        self.client.identity.return_value = dict(account_id=VER)
        with self.assertRaises(ValueError):
            cli(ladder, *args)
