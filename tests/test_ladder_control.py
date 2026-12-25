"""Offline checks for Botzone's non-idempotent ladder endpoint."""

import json
import unittest
from unittest.mock import Mock, patch

from test_botzone import BOT, GAME, MID, VER, cli, skill
from _botzone import ladder_control as control
from _botzone.session import Uncertain

ladder = skill("ladder")
ITEM = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Demo</h4></a>'
ARGS = (BOT, "--author-id", MID, "--version-id", VER)
APPLY = ("--apply", "--accept-score-reset")


def live(ranked, **changes):
    row = dict(bot_id=BOT, game_id=GAME, author_id=MID, version_id=VER, disabled=False, ranked=ranked,
               rank=5 if ranked else None, score=1024, ranked_version_id=VER if ranked else None)
    return {**row, **changes}


class LadderControl(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.require.return_value = ITEM
        for key, val in (("Session", self.client), ("status", live(False)), ("public_bot", live(False))):
            ctx = patch.object(control, key, return_value=val)
            setattr(self, key, ctx.start())
            self.addCleanup(ctx.stop)

    def test_verify_needs_no_credentials_and_reports_older_version(self):
        self.status.return_value = live(True, ranked_version_id=GAME)
        result = cli(ladder, "verify", BOT, "--version-id", VER)
        self.assertTrue(result["ranked"])
        self.assertFalse(result["on_ladder"])
        self.Session.assert_not_called()

    def test_previews_and_noop_never_toggle(self):
        for action, ranked in (("join", True), ("leave", False)):
            self.status.return_value = live(ranked)
            self.assertFalse(cli(ladder, action, *ARGS, "--apply")["changed"])
            self.status.return_value = live(not ranked)
            preview = cli(ladder, action, *ARGS)
            self.assertTrue(preview["score_reset_risk"])
            self.assertTrue(preview["dry_run"])
            with self.assertRaisesRegex(ValueError, "accept-score-reset"):
                cli(ladder, action, *ARGS, "--apply")
        self.client.fetch.assert_not_called()

    def test_version_ownership_disabled_and_replacement(self):
        for row in (live(False, author_id=GAME), live(False, version_id=BOT), live(False, disabled=True),
                    live(True, ranked_version_id=MID)):
            self.status.return_value = row
            with self.assertRaises(ValueError):
                cli(ladder, "join", *ARGS, *APPLY)
        self.status.return_value = live(False)
        self.client.require.return_value = ITEM.replace(BOT, MID)
        with self.assertRaises(ValueError):
            cli(ladder, "join", *ARGS, *APPLY)
        self.client.require.return_value += ITEM
        self.public_bot.return_value = live(True, bot_id=MID)
        with self.assertRaisesRegex(ValueError, "其他 Bot"):
            cli(ladder, "join", *ARGS, *APPLY)
        self.client.fetch.assert_not_called()

    def test_state_change_before_post(self):
        self.status.side_effect = [live(False), live(True)]
        with self.assertRaisesRegex(ValueError, "状态已变化"):
            cli(ladder, "join", *ARGS, *APPLY)
        self.client.fetch.assert_not_called()

    def test_post_once_and_read_back_each_direction(self):
        for action, desired in (("join", True), ("leave", False)):
            self.status.side_effect = [live(not desired), live(not desired), live(desired)]
            self.client.fetch.return_value = (json.dumps(dict(success=True, bot=live(desired))).encode(), {})
            value = cli(ladder, action, *ARGS, *APPLY)
            self.assertEqual(value["on_ladder"], desired)
            self.assertTrue(value["changed"])
            self.client.fetch.assert_called_once_with("/mybots/rankbot", data=("botid=" + BOT).encode())
            self.client.fetch.reset_mock()

    def test_timeout_or_stale_readback_never_retries(self):
        for response in (Uncertain(), (b'{"success":true,"bot":{"ranked":true}}', {})):
            self.client.fetch.side_effect = [response]
            with self.assertRaisesRegex(Uncertain, "verify"):
                cli(ladder, "join", *ARGS, *APPLY)
            self.client.fetch.assert_called_once()
            self.client.fetch.reset_mock()

    def test_history_only_returns_verified_links(self):
        args = ("history", BOT, "--author-id", MID)
        data = dict(success=True, bot=dict(_id=BOT, user=dict(_id=MID)))
        row = f'<tr><td>private</td><td><a href="/match/{GAME}">link</a></td></tr>'
        for table in (None, "<tr>broken</tr>", row.replace("/match/", "https://example.invalid/match/")):
            self.client.fetch.return_value = (json.dumps(dict(data, table=table)).encode(), {})
            with self.assertRaises(ValueError):
                cli(ladder, *args)
        self.client.fetch.return_value = (json.dumps(dict(data, table=row * 2)).encode(), {})
        result = cli(ladder, *args)
        self.assertEqual(result["match_ids"], [GAME])
        self.assertNotIn("private", json.dumps(result))
        self.client.require.assert_called_with(MID)
