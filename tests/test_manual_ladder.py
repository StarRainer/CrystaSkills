"""Synthetic rank forms and match receipts. No account or network access."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from test_botzone import BOT, GAME, MID, VER, cli, skill
from _botzone import RateLimited, challenge, manual
from _botzone.forms import Rejected
from _botzone.rankmatch import RankMatch
from _botzone.session import AuthRequired, Uncertain

ladder = skill("ladder")
doctor = skill("doctor")
OWNER, HIGH, LOW, RIVAL, COPY = (c * 24 for c in "12345")
ARGS = (BOT, "--author-id", OWNER, "--version-id", VER)
SELECT = ("--strategy", "highest")
REQUEST = ("--request-id", "slot-1", "--wait", "1")
APPLY = (*ARGS, *SELECT, *REQUEST, "--apply")
CHECK = (*ARGS, *REQUEST, "--check")
LISTING = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Home</h4></a>'


def player(bid, rank, score):
    own = bid == BOT
    return dict(bot_id=bid, game_id=GAME, game="Amazons", name="Home" if own else "Other",
                author_id=OWNER if own else RIVAL, author="me" if own else "op",
                score=score, rank=rank, version=0, version_id=VER if own else COPY, disabled=False,
                ranked=True, ranked_version=0, ranked_version_id=VER if own else COPY)


PLAYERS = {BOT: player(BOT, 60, 1000), HIGH: player(HIGH, 37, 1100), LOW: player(LOW, 81, 990)}


def row(bid, flags="", attributes=""):
    item = PLAYERS[bid]
    return f"""
    <tr class="{flags}"><td>
    <input type="checkbox" name="{bid}" value="true" {attributes}/>
    <div class="matchresult botblock">
    <a class="smallusername" href="/account/{item['author_id']}">{item['author']}</a>
    <a class="botname nonpublic">{item['name']} <span class="version">0</span></a>
    <a class="botaction bottom rank" href="/game/ranklist/{GAME}/{bid}">View</a></div>
    </td><td>{item['score']:.2f}</td><td><pre>untrusted</pre></td><td>0</td><td></td></tr>"""


def form(*others, quota="2 / 3"):
    def field(label, value):
        return f'<span class="pull-left">{label}</span><span class="pull-right">{value}</span>'

    return f"""
    <form id="other"><input type="checkbox" name="{GAME}"/></form>
    <form id="frmRankMatch">{field("游戏", "Amazons")}{field("Bot 名", "Home")}
    {field("Bot 最新版本", 0)}{field("今日使用次数", quota)}{field("已经选取的 Bot 数目", "1 / 2")}
    <a data-submitform="#frmRankMatch">Go</a><table id="tabBots">
    <tr><th>Bot 名</th><th>排名分</th></tr>
    {row(BOT, "disabled selected", "checked ")}{''.join(others)}</table></form>"""


def history(mid=MID, version=0):
    def seat(bid, points, number):
        item = PLAYERS[bid]
        return f"""<div class="matchresult"><div class="score">{points}</div>
        <a class="smallusername">{item['author']}</a>
        <a class="botname">{item['name']} <span class="version">{number}</span></a>
        <a href="/game/ranklist/{GAME}/{bid}"></a></div>"""

    return (f'<tr><td>today</td><td>{seat(HIGH, 0, version)}{seat(BOT, 2, 0)}</td>'
            f'<td><a href="/match/{mid}">回放</a></td></tr>')


def replay():
    names = [dict(name="[op]Other", id=COPY), dict(name="[me]Home", id=VER)]
    log = [{"0": {"verdict": "OK"}}, {"output": {"command": "finish", "content": {"0": 0, "1": 2}}}]
    return f"var playerNames = {json.dumps(names)};\nvar _rawLogJSON = {json.dumps(log)};"


class ManualForm(unittest.TestCase):
    def parse(self, html):
        return RankMatch(PLAYERS[BOT]).parse(html)

    def test_scope_disabled_and_quota(self):
        for disabled in [row(HIGH, "disabled"), row(HIGH, attributes="disabled ")]:
            result = self.parse(form(disabled, row(LOW)))
            self.assertEqual([p["bot_id"] for p in result["candidates"]], [LOW])
            self.assertEqual(result["quota"], dict(used=2, limit=3, remaining=1))
        self.assertEqual(self.parse(form())["reason"], "empty")
        self.assertEqual(self.parse(form(row(LOW), quota="3 / 3"))["reason"], "quota_exhausted")
        inactive = form(row(LOW)).replace("<a data-submitform", '<a class="disabled" data-submitform')
        self.assertEqual(self.parse(inactive)["reason"], "unavailable")

    def test_wrong_form_fails_closed(self):
        html = form(row(HIGH))
        for bad in [html + html, html[:-9], form(row(HIGH), row(HIGH)), html.replace("checked", ""),
                    html.replace("1 / 2", "1 / 4"), html.replace("tabBots", "other"),
                    html.replace("Amazons", "Go"), html.replace(GAME, MID),
                    html.replace('class="version">0', 'class="version">1'),
                    html.replace("2 / 3", "?"), html.replace("1100.00", "NaN"),
                    html.replace('name="' + HIGH, 'name="' + LOW), html.replace("disabled selected", "selected")]:
            with self.subTest(case=bad[-100:]), self.assertRaises(ValueError):
                self.parse(bad)


class ManualCommands(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.client = Mock()
        self.client.identity.return_value = dict(account_id=OWNER)
        self.client.require.return_value = LISTING
        self.roster = form(row(LOW), row(HIGH))
        self.client.html.side_effect = lambda path: LISTING if path == "/mybots" else self.roster
        self.stub(ladder, "Session", return_value=self.client)
        self.stub(challenge, "Session", return_value=self.client)
        self.stub(challenge, "directory", return_value=self.base)
        self.stub(manual, "public_bot", return_value=PLAYERS[BOT])
        self.ranking = self.stub(manual, "status", side_effect=lambda bid: PLAYERS[bid].copy())
        self.stub(challenge.ladder_control, "recent", return_value={"match_ids": []})
        self.table = self.stub(challenge.ladder_control, "history_table", return_value=history())
        self.replay = self.stub("_botzone.matchlist", "page", return_value=replay())
        self.public = self.stub(challenge, "for_version", return_value={"matches": []})
        self.post = self.stub(challenge, "post", return_value=dict(success=True, matchid=MID))

    def stub(self, obj, key, **kwargs):
        context = (patch(obj + "." + key, **kwargs) if isinstance(obj, str) else
                   patch.object(obj, key, **kwargs))
        self.addCleanup(context.stop)
        return context.start()

    def test_lookup_and_selection_never_add_outside_players(self):
        self.stub(manual, "select_game", return_value={"game_id": GAME})
        info = cli(ladder, "opponents", "--game", "亚马逊棋")
        self.assertEqual(info["kind"], "manual_opponents")
        self.assertEqual(len(info["candidates"]), 2)
        self.ranking.assert_not_called()
        for strategy, expected in [("highest", HIGH), ("above", HIGH), ("lowest", LOW), ("below", LOW)]:
            selected = cli(ladder, "opponents", BOT, "--strategy", strategy)["selected"]
            self.assertEqual(selected["bot_id"], expected)
        self.assertEqual(cli(ladder, "opponents", BOT, "--opponent", MID)["reason"], "opponent_unavailable")
        self.post.assert_not_called()

    def test_tie_uses_rank_and_never_silently_skips_a_stale_choice(self):
        with patch.dict(PLAYERS, {LOW: player(LOW, 36, 1100)}):
            self.roster = form(row(HIGH), row(LOW))
            self.assertEqual(cli(ladder, "opponents", BOT, *SELECT)["selected"]["bot_id"], LOW)
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *APPLY)
        self.post.assert_not_called()

    def test_preview_and_validation_never_submit(self):
        self.assertTrue(cli(ladder, "challenge", *ARGS, *SELECT)["dry_run"])
        for args in [(*ARGS, *SELECT, "--apply"), (*ARGS, *REQUEST, "--apply"),
                     (BOT, "--author-id", MID, "--version-id", VER, *SELECT),
                     (BOT, "--author-id", OWNER, "--version-id", MID, *SELECT)]:
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *args)
        self.roster = form(row(LOW), quota="3 / 3")
        self.assertFalse(cli(ladder, "challenge", *APPLY)["ready"])
        self.roster = form(row(LOW))
        result = cli(ladder, "challenge", *ARGS, "--opponent", HIGH, *REQUEST, "--apply")
        self.assertFalse(result["ready"])
        self.post.assert_not_called()

    def test_ambiguous_account_and_version_changes(self):
        self.client.html.side_effect = [LISTING + LISTING]
        with self.assertRaises(ValueError):
            cli(ladder, "opponents", BOT)
        self.client.html.side_effect = [LISTING, self.roster]
        with patch.dict(PLAYERS, {HIGH: dict(PLAYERS[HIGH], ranked_version_id=GAME)}):
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *APPLY)
        self.post.assert_not_called()

    def test_withdrawn_between_selection_and_send(self):
        self.client.html.side_effect = [LISTING, self.roster, form(row(LOW))]
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *ARGS, "--opponent", HIGH, *REQUEST, "--apply")
        self.post.assert_not_called()

    def test_strategy_reselects_from_current_form(self):
        self.client.html.side_effect = [LISTING, form(row(LOW)), self.roster]
        result = cli(ladder, "challenge", *APPLY)
        self.assertEqual(result["event"], "verified")
        self.assertEqual(result["opponent"]["bot_id"], HIGH)
        self.post.assert_called_once()

    def test_receipt_replay_and_restart(self):
        result = cli(ladder, "challenge", *APPLY)
        self.post.assert_called_once_with(self.client, "/game/ranklist/match/" + BOT, {BOT: "true", HIGH: "true"})
        self.assertEqual(result["event"], "verified")
        self.assertEqual((result["seat"], result["result"], result["scores"]), (1, "win", [0, 2]))
        self.assertTrue(result["ranked_confirmed"])
        self.assertEqual(cli(ladder, "challenge", *APPLY), result)
        self.assertEqual(cli(ladder, "challenge", *CHECK), result)
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *ARGS, "--opponent", LOW, *REQUEST, "--apply")
        self.assertEqual(self.post.call_count, 1)

    def test_unknown_receipt_fences_new_operations(self):
        self.post.side_effect = Uncertain("timeout")
        result = cli(ladder, "challenge", *APPLY)
        self.assertEqual(result["event"], "uncertain")
        challenge.ladder_control.recent.return_value = {"match_ids": [MID]}
        self.assertEqual(cli(ladder, "challenge", *APPLY)["unconfirmed_ids"], [MID])
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *ARGS, *SELECT, "--apply", "--request-id", "new")
        self.assertEqual(self.post.call_count, 1)

    def test_malformed_receipt_is_uncertain(self):
        self.post.return_value = {"success": True, "matchid": "not-a-match"}
        self.assertEqual(cli(ladder, "challenge", *APPLY)["event"], "uncertain")
        self.replay.assert_not_called()

    def test_rejected_request_is_not_retried(self):
        self.post.side_effect = Rejected()
        self.assertEqual(cli(ladder, "challenge", *APPLY)["event"], "rejected")
        self.assertFalse(cli(ladder, "challenge", *APPLY)["submitted"])
        self.assertEqual(self.post.call_count, 1)

    def test_interleaved_match_and_conflicting_version(self):
        self.table.return_value = history(GAME)
        result = cli(ladder, "challenge", *APPLY)
        self.assertEqual(result["event"], "submitted")
        self.assertFalse(result["ranked_confirmed"])
        self.table.return_value = history(version=9)
        self.assertIn("warning", cli(ladder, "challenge", *CHECK))
        self.table.return_value = history()
        self.assertEqual(cli(ladder, "challenge", *CHECK)["event"], "verified")
        self.assertEqual(self.post.call_count, 1)

    def test_old_receipt_never_matches(self):
        challenge.ladder_control.recent.return_value = {"match_ids": [MID]}
        self.assertEqual(cli(ladder, "challenge", *APPLY)["event"], "uncertain")
        self.replay.assert_not_called()

    def test_public_finish_alone_does_not_confirm_ranking(self):
        self.table.return_value = ""
        table = challenge.MatchTable()
        table.feed(history())
        table.rows[0].update(status="已完成", game="Amazons", selfplay=False)
        self.public.return_value = {"matches": table.rows}
        result = cli(ladder, "challenge", *APPLY)
        self.assertTrue(result["finished"])
        self.assertFalse(result["ranked_confirmed"])
        self.table.return_value = history()
        self.assertEqual(cli(ladder, "challenge", *CHECK)["event"], "verified")
        self.post.assert_called_once()

    def test_pending_rate_limit_stops_without_requery(self):
        self.post.side_effect = RateLimited()
        with self.assertRaises(Uncertain):
            cli(ladder, "challenge", *APPLY)
        challenge.ladder_control.recent.assert_called_once()
        self.assertEqual(cli(ladder, "challenge", *CHECK)["event"], "uncertain")
        self.post.assert_called_once()

    def test_request_was_recorded_before_unexpected_exit(self):
        self.post.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            cli(ladder, "challenge", *APPLY)
        self.assertEqual(cli(ladder, "challenge", *APPLY)["event"], "uncertain")
        self.post.assert_called_once()

    def test_torn_record_blocks_submission(self):
        (self.base / "events.jsonl").write_text('{"event":', encoding="utf8")
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *APPLY)
        self.post.assert_not_called()

    def test_missing_session_and_redirected_profile(self):
        self.stub(doctor, "Session", side_effect=AuthRequired())
        self.stub(doctor, "page", return_value="")
        self.stub(manual, "temporary_profile", return_value=True)
        self.assertEqual(cli(doctor, BOT)["checks"]["session"], "not_visible")
        self.post.assert_not_called()

    def test_preflight(self):
        self.stub(doctor, "Session", return_value=self.client)
        self.stub(doctor, "directory", return_value=self.base)
        probe = self.stub(doctor, "page", return_value="")
        self.stub(manual, "temporary_profile", return_value=False)
        report = cli(doctor, *ARGS, *SELECT)
        self.assertTrue(report["ready"])
        self.assertEqual(report["candidates"], 2)
        self.client.html.side_effect = AuthRequired()
        self.assertEqual(cli(doctor, BOT)["checks"]["identity"], "login_expired_or_denied")
        probe.side_effect = RateLimited()
        self.assertEqual(cli(doctor, BOT)["checks"]["network"], "rate_limited")
        probe.side_effect = ValueError("sensitive")
        self.assertNotIn("sensitive", json.dumps(cli(doctor, BOT)))
        self.post.assert_not_called()
