"""Synthetic rank forms and match receipts. No account or network access."""

import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cli_helpers import BOT, GAME, MID, VER, cli, isolated_profile, skill
from _botzone import RateLimited, challenge, ladder_state, manual, session
from _botzone.matchlist import MatchTable
from _botzone.forms import Rejected
from _botzone.errors import Problem
from _botzone.rankmatch import RankMatch
from _botzone.session import Uncertain

ladder = skill("ladder")
OWNER, HIGH, LOW, RIVAL, COPY = (c * 24 for c in "12345")
SELECT = (BOT, "highest")
APPLY = (*SELECT, "--wait", "1", "--apply", OWNER)
CHECK = (BOT, "--wait", "1", "--reconcile")
LISTING = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Home</h4></a>'


def player(bid, rank, score):
    own = bid == BOT
    return dict(bot_id=bid, game_id=GAME, game="Amazons", name="Home" if own else "Other",
                author_id=OWNER if own else RIVAL, author="me" if own else "op",
                score=score, rank=rank, version=0, version_id=VER if own else COPY, disabled=False,
                simple_io=True, persistent=False, open_source=False,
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
        self.base = Path(tmp.name).resolve()
        self.client = Mock()
        self.client.identity.return_value = dict(account_id=OWNER)
        self.client.require.return_value = LISTING
        self.roster = form(row(LOW), row(HIGH))
        self.client.html.side_effect = lambda path: LISTING if path == "/mybots" else self.roster
        self.stub(ladder, "Session", return_value=self.client)
        self.stub(challenge, "Session", return_value=self.client)
        self.stub(ladder_state, "directory", return_value=self.base)
        self.enterContext(isolated_profile(self.base))
        self.ranking = self.stub(manual, "status", side_effect=lambda bid: PLAYERS[bid].copy())
        self.real_recent = challenge.ladder_control.recent
        self.stub(challenge.ladder_control, "recent", return_value={"match_ids": []})
        self.table = Mock(return_value=history())
        self.stub(challenge.ladder_control, "history_table", side_effect=lambda *_: (self.table(), GAME, OWNER))
        self.replay = self.stub("_botzone.matchlist", "page", return_value=replay())
        self.public = self.stub(challenge, "for_version", return_value={"matches": []})
        self.post = self.stub(challenge, "post", return_value=dict(success=True, matchid=MID))

    def stub(self, obj, key, **kwargs):
        context = (patch(obj + "." + key, **kwargs) if isinstance(obj, str) else
                   patch.object(obj, key, **kwargs))
        self.addCleanup(context.stop)
        return context.start()

    def submit(self):
        self.assertTrue(cli(ladder, "challenge", *SELECT)["ready"])
        return cli(ladder, "challenge", *APPLY)

    def test_disabled_ancestor_excludes_a_player_from_strategy_and_exact_choice(self):
        inactive = row(HIGH).replace("<input ", "<fieldset disabled><fieldset><input ")
        inactive = inactive.replace("/>", "/></fieldset></fieldset>", 1)
        self.roster = form(inactive, row(LOW))
        self.assertEqual(cli(ladder, "challenge", *SELECT)["selected"]["bot_id"], LOW)
        self.assertFalse(cli(ladder, "challenge", BOT, HIGH)["ready"])
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", BOT, HIGH, "--apply", OWNER)
        self.post.assert_not_called()

    def test_lookup_and_selection_never_add_outside_players(self):
        self.stub(manual, "select_game", return_value={"game_id": GAME})
        info = cli(ladder, "opponents", "--game", "亚马逊棋")
        self.assertEqual(info["kind"], "manual_opponents")
        self.assertEqual(len(info["candidates"]), 2)
        self.ranking.assert_called_once_with(BOT)
        for strategy, expected in [("highest", HIGH), ("above", HIGH), ("lowest", LOW), ("below", LOW)]:
            selected = cli(ladder, "opponents", BOT, strategy)["selected"]
            self.assertEqual(selected["bot_id"], expected)
        self.assertEqual(cli(ladder, "opponents", BOT, MID)["reason"], "opponent_unavailable")
        self.assertEqual(cli(ladder, "opponents")["bot"]["bot_id"], BOT)
        self.post.assert_not_called()

    def test_ambiguous_account_or_invalid_version(self):
        other = LISTING.replace(BOT, MID).replace("Home", "Other")
        self.stub(manual, "select_game", return_value={"game_id": GAME})
        self.client.html.side_effect = [LISTING + LISTING, LISTING + other]
        with self.assertRaisesRegex(ValueError, "Duplicate Bot ID"):
            cli(ladder, "opponents", BOT)
        with self.assertRaisesRegex(ValueError, "Other.*" + MID):
            cli(ladder, "opponents", "--game", "Amazons")
        self.client.html.side_effect = lambda path: LISTING if path == "/mybots" else self.roster
        with patch.dict(PLAYERS, {BOT: dict(PLAYERS[BOT], ranked_version_id=GAME)}):
            for args in [("opponents", BOT), ("opponents", *SELECT), ("challenge", *SELECT)]:
                with self.assertRaises(ValueError):
                    cli(ladder, *args)
        self.post.assert_not_called()

    def test_tie_and_eligibility_checks(self):
        with patch.dict(PLAYERS, {LOW: player(LOW, 36, 1100)}):
            self.roster = form(row(HIGH), row(LOW))
            self.assertEqual(cli(ladder, "opponents", *SELECT)["selected"]["bot_id"], LOW)
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *SELECT)
        self.roster = form(row(LOW), quota="3 / 3")
        self.assertFalse(cli(ladder, "challenge", *SELECT)["ready"])
        self.roster = form(row(LOW))
        self.assertFalse(cli(ladder, "challenge", BOT, HIGH)["ready"])
        self.post.assert_not_called()

    def test_adjacent_ranks_use_form_precision_and_reject_conflicts(self):
        for strategy, bid, rank, score in (("above", LOW, 59, 1000.004), ("below", HIGH, 61, 999.996)):
            with patch.dict(PLAYERS, {BOT: player(BOT, 60, score), bid: player(bid, rank, score)}):
                self.roster = form(row(LOW), row(HIGH))
                self.assertEqual(cli(ladder, "challenge", BOT, strategy)["selected"]["bot_id"], bid)
        with patch.dict(PLAYERS, {LOW: player(LOW, 37, 1100)}):
            self.roster = form(row(LOW), row(HIGH))
            with self.assertRaisesRegex(ValueError, "Conflicting opponent ranks"):
                cli(ladder, "challenge", *SELECT)
        self.post.assert_not_called()

    def test_listing_version_changed_after_preview(self):
        cli(ladder, "challenge", *SELECT)
        self.client.require.return_value = LISTING.replace("</a>", '<span itemprop="version">1</span></a>')
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *APPLY)
        self.post.assert_not_called()

    def test_bad_flags_and_repeated_options_stop_before_session(self):
        with patch("sys.stderr", io.StringIO()):
            for args in [(*APPLY, "--apply", MID), (*APPLY, "--wait", "2"), (*APPLY, "--reconcile"),
                         (*APPLY, "--request-id", "other"), (*SELECT, "--strategy", "lowest"),
                         (*SELECT, "--opponent", LOW), (*SELECT, "--apply"), (BOT, HIGH, LOW), (BOT, BOT)]:
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    cli(ladder, "challenge", *args)
            for args in [(BOT, "--game", "Amazons"), (BOT, "--preflight"), (BOT, "--version-id", VER)]:
                with self.assertRaises(SystemExit):
                    cli(ladder, "opponents", *args)
        for args in [(*SELECT, "--wait", "2"), (*SELECT, "--wait", "301", "--apply", OWNER)]:
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *args)
        challenge.Session.assert_not_called()
        self.post.assert_not_called()

    def test_challenge_requires_target_except_read_only_recovery(self):
        for extras in [(), ("--apply", OWNER), ("--dry-run",), ("--wait", "5"), ("",), ("unknown",),
                       ("highest", "--reconcile"), ("--reconcile", HIGH), ("--reconcile", "--apply", OWNER),
                       ("highest", "--dry-run")]:
            with self.subTest(extras=extras), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as e:
                cli(ladder, "challenge", BOT, *extras)
            self.assertEqual(e.exception.code, 2)
        challenge.Session.assert_not_called()
        self.post.assert_not_called()
        self.assertFalse(list(self.base.iterdir()))

    def test_challenge_help_distinguishes_required_target_and_recovery(self):
        with patch("sys.stdout", io.StringIO()) as output, self.assertRaises(SystemExit) as exit_code:
            cli(ladder, "challenge", "--help")
        self.assertEqual(exit_code.exception.code, 0)
        help_text = output.getvalue()
        self.assertIn("challenge BOT_ID TARGET", help_text)
        self.assertIn("challenge BOT_ID --reconcile", help_text)
        self.assertNotIn("[TARGET]", help_text)
        for strategy in manual.STRATEGIES:
            self.assertIn(strategy, help_text)

    def test_preview_bound_to_account_bot_choice_and_both_versions(self):
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *APPLY)
        for args in [(BOT, HIGH, "--apply", OWNER), (BOT, "highest", "--apply", MID), (LOW, "highest", "--apply", OWNER)]:
            cli(ladder, "challenge", *SELECT)
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *args)
        for bid in (BOT, HIGH):
            cli(ladder, "challenge", *SELECT)
            with patch.dict(PLAYERS, {bid: dict(PLAYERS[bid], version_id=GAME, ranked_version_id=GAME)}):
                with self.assertRaises(ValueError):
                    cli(ladder, "challenge", *APPLY)
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *APPLY)
        self.post.assert_not_called()

    def test_shared_terminal_is_not_permission_to_borrow_another_shells_challenge(self):
        with patch.dict("os.environ", {"WT_SESSION": "inherited"}, clear=True):
            for parent, peer in ((101, 202), (202, 101)):
                with patch("os.getppid", return_value=parent):
                    cli(ladder, "challenge", *SELECT)
                with patch("os.getppid", return_value=peer), self.assertRaisesRegex(ValueError, "Preview this operation first"):
                    cli(ladder, "challenge", *APPLY)
                if parent == 101:
                    with patch("os.getppid", return_value=parent):
                        self.assertTrue(cli(ladder, "challenge", *APPLY)["ranked_confirmed"])
        self.post.assert_called_once()

    def test_shared_parent_cannot_transfer_a_challenge_across_ssh_terminals(self):
        with patch.dict("os.environ", {"SSH_TTY": "/dev/pts/1"}, clear=True), patch("os.getppid", return_value=1):
            cli(ladder, "challenge", *SELECT)
            with patch.dict("os.environ", SSH_TTY="/dev/pts/2"), self.assertRaisesRegex(ValueError, "Preview this operation first"):
                cli(ladder, "challenge", *APPLY)
            self.assertTrue(cli(ladder, "challenge", *APPLY)["ranked_confirmed"])
        self.post.assert_called_once()

    def test_schedule_uses_one_run_id_across_shells(self):
        with patch.dict("os.environ", BOTZONE_TASK_ID="morning-run"):
            with patch("os.getppid", return_value=100):
                cli(ladder, "challenge", *SELECT)
            with patch.dict("os.environ", BOTZONE_TASK_ID="other-run"), self.assertRaisesRegex(ValueError, "Preview this operation first"):
                cli(ladder, "challenge", *APPLY)
            with patch("os.getppid", return_value=202):
                self.assertTrue(cli(ladder, "challenge", *APPLY)["ranked_confirmed"])
        self.post.assert_called_once()

    def test_schedule_cannot_use_manual_choice_or_leave_a_second_challenge_ready(self):
        manual_choice = (BOT, LOW)
        with patch.dict("os.environ", CODEX_THREAD_ID="manual"):
            cli(ladder, "challenge", *manual_choice)
        with patch.dict("os.environ", CODEX_THREAD_ID="daily"):
            cli(ladder, "challenge", *SELECT)
            with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                cli(ladder, "challenge", *manual_choice, "--apply", OWNER)
            self.assertTrue(cli(ladder, "challenge", *APPLY)["ranked_confirmed"])
        with patch.dict("os.environ", CODEX_THREAD_ID="manual"):
            with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                cli(ladder, "challenge", *manual_choice, "--apply", OWNER)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[2], {BOT: "true", HIGH: "true"})

    def test_an_apply_cannot_pick_up_a_preview_created_during_account_check(self):
        def account_check(account):
            with self.assertRaisesRegex(ValueError, "Another process"):
                cli(ladder, "challenge", *SELECT)
            return LISTING

        self.client.require.side_effect = account_check
        with self.assertRaisesRegex(ValueError, "Preview this operation first"):
            cli(ladder, "challenge", *APPLY)
        self.client.require.assert_called_once_with(OWNER)
        self.post.assert_not_called()

    def test_uncertain_schedule_blocks_other_tasks_even_with_prior_preview(self):
        cli(ladder, "challenge", *SELECT)
        with patch.dict("os.environ", BOTZONE_TASK_ID="scheduled"):
            self.post.side_effect = Uncertain("timeout")
            self.assertEqual(self.failure(self.submit)["event"], "uncertain")
        for args in (SELECT, APPLY):
            with self.assertRaises(Uncertain) as stopped:
                cli(ladder, "challenge", *args)
            info = stopped.exception.details
            self.assertEqual((info["error_code"], info["phase"]), ("PENDING_OPERATION", "preflight"))
            self.assertEqual(info["next_command"], ["ladder.py", "challenge", BOT, "--reconcile"])
        self.post.assert_called_once()

    def test_own_status_rechecked_before_send(self):
        cli(ladder, "challenge", BOT, "above")
        self.ranking.side_effect = [PLAYERS[BOT], PLAYERS[HIGH], dict(PLAYERS[BOT], ranked=False)]
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", BOT, "above", "--apply", OWNER)
        self.post.assert_not_called()

    def test_withdrawn_between_selection_and_send(self):
        cli(ladder, "challenge", BOT, HIGH)
        self.client.html.side_effect = [self.roster, form(row(LOW))]
        result = cli(ladder, "challenge", BOT, HIGH, "--apply", OWNER)
        self.assertEqual(result["event"], "not_submitted")
        self.post.assert_not_called()

    def test_repeated_runs_use_current_candidates_and_require_a_fresh_target(self):
        self.roster = form(row(LOW))
        first = cli(ladder, "challenge", *SELECT)
        self.assertEqual(first["selected"]["bot_id"], LOW)
        self.roster = form(row(LOW), row(HIGH))
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            cli(ladder, "challenge", BOT, "--apply", OWNER)
        for action in ("opponents", "challenge"):
            with self.subTest(action=action):
                self.assertEqual(cli(ladder, action, *SELECT)["selected"]["bot_id"], HIGH)
                self.assertEqual(cli(ladder, action, BOT, LOW)["selected"]["bot_id"], LOW)
        self.post.assert_not_called()

    def test_strategy_reselects_from_current_form(self):
        cli(ladder, "challenge", *SELECT)
        self.client.html.side_effect = [form(row(LOW)), self.roster]
        result = cli(ladder, "challenge", *APPLY)
        self.assertEqual(result["event"], "verified")
        self.assertEqual(result["opponent"]["bot_id"], HIGH)
        self.post.assert_called_once()

    def test_receipt_replay_and_restart(self):
        plan = cli(ladder, "challenge", *SELECT)
        self.assertTrue(plan["dry_run"] and plan["ready"])
        self.assertNotIn("request_id", plan)
        self.post.assert_not_called()
        self.assertNotIn("preview_id", plan)
        result = cli(ladder, "challenge", *APPLY)
        self.post.assert_called_once_with(self.client, "/game/ranklist/match/" + BOT, {BOT: "true", HIGH: "true"})
        self.assertEqual(result["event"], "verified")
        self.assertEqual((result["seat"], result["result"], result["scores"]), (1, "win", [0, 2]))
        self.assertTrue(result["ranked_confirmed"])
        self.assertEqual(len(ladder_state.records(self.base)), 1)
        for args in (APPLY, CHECK):
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", *args)
        self.assertEqual(self.post.call_count, 1)

    def failure(self, operation, *args):
        with self.assertRaises(Problem) as failed:
            operation(*args)
        return failed.exception.details

    def test_failed_challenge_uses_stderr_and_nonzero_exit(self):
        def run():
            with patch("sys.stdout", io.StringIO()) as out, patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(ladder.run(self.submit), 1)
                self.assertEqual(out.getvalue(), "")
                return json.loads(err.getvalue())

        self.post.side_effect = Rejected()
        self.assertEqual(run()["error_code"], "REJECTED")
        self.post.side_effect = Uncertain("private", cause_code="READ_TIMEOUT")
        info = run()
        self.assertEqual((info["cause_code"], info["phase"]), ("READ_TIMEOUT", "submit"))
        self.assertEqual(info["next_command"], ["ladder.py", "challenge", BOT, "--reconcile"])
        self.assertNotIn("private", str(info))
        self.assertEqual(self.post.call_count, 2)

    def test_limited_challenge_verification_preserves_wait(self):
        self.table.side_effect = RateLimited(after=27)
        result = self.failure(self.submit)
        self.assertEqual((result["error_code"], result["phase"], result["retry_after"]), ("RATE_LIMITED", "verify", 27))
        self.post.assert_called_once()

    def test_unknown_receipt_fences_new_operations(self):
        self.post.side_effect = Uncertain("timeout")
        self.assertEqual(self.failure(self.submit)["event"], "uncertain")
        challenge.ladder_control.recent.return_value = {"match_ids": [MID]}
        self.assertEqual(self.failure(cli, ladder, "challenge", *CHECK)["unconfirmed_ids"], [MID])
        for args in [APPLY, SELECT, (LOW, "--reconcile")]:
            with self.assertRaises(Uncertain):
                cli(ladder, "challenge", *args)
        self.assertEqual(self.post.call_count, 1)

    def test_unrecognized_challenge_stays_pending_without_resubmission(self):
        data = dict(event="sending", request_id="a" * 32, bot=PLAYERS[BOT], opponent=PLAYERS[HIGH], before=[])
        path = self.base / "events.jsonl"
        path.write_text(json.dumps(data) + "\n", encoding="utf8")
        original = path.read_bytes()
        for args in (SELECT, APPLY, CHECK):
            with self.subTest(args=args), self.assertRaises(Uncertain) as error:
                cli(ladder, "challenge", *args)
            self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
            self.assertEqual(path.read_bytes(), original)
        self.post.assert_not_called()

    def test_recovery_requires_one_unambiguous_receipt_for_the_current_account(self):
        pending = dict(format=ladder_state.JOURNAL_FORMAT, event="submitted", request_id="a" * 32,
                       bot=PLAYERS[BOT], opponent=PLAYERS[HIGH],
                       match_id=MID, strategy="highest", submitted=True, before=[])
        path = self.base / "events.jsonl"
        def save(*items):
            path.write_text("".join(json.dumps(r) + "\n" for r in items), encoding="utf8")
        save(pending, dict(pending, request_id="b" * 32, match_id=GAME))
        with self.assertRaises(Uncertain):
            cli(ladder, "challenge", *CHECK)
        save(dict(pending, bot=dict(PLAYERS[BOT], author_id=RIVAL)))
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *CHECK)
        save(dict(pending, before=[MID]))
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *CHECK)
        for flags in (dict(submitted=False, ranked_confirmed=True), dict(finished=True), dict(submitted=False)):
            save(dict(pending, **flags))
            with self.assertRaisesRegex(ValueError, "status and receipt disagree"):
                cli(ladder, "challenge", *CHECK)
        save(pending, dict(pending, event="verified", finished=True, ranked_confirmed=True,
                           bot=dict(PLAYERS[BOT], author_id=RIVAL)))
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *SELECT)
        save(pending)
        self.assertTrue(cli(ladder, "challenge", *CHECK)["ranked_confirmed"])
        self.post.assert_not_called()

    def test_history_and_confirmation_reject_same_ambiguous_row(self):
        recent = self.real_recent(self.client, Mock(bot_id=BOT))
        match, = recent["matches"]
        self.assertEqual((match["date"], match["seat"], match["result"]), ("today", 1, "win"))
        self.assertEqual(match["players"][0]["bot_id"], HIGH)
        self.table.return_value = history().replace("<td>today", f'<td><a href="/match/{GAME}"></a>today')
        with self.assertRaises(ValueError):
            self.real_recent(self.client, Mock(bot_id=BOT))
        self.assertIn("warning", self.failure(self.submit))
        self.assertIn("warning", self.failure(cli, ladder, "challenge", *CHECK))
        self.post.assert_called_once()

    def test_conflicting_history_game_bot_and_author(self):
        link = f'<a href="/game/ranklist/{GAME}/{HIGH}"></a>'
        for broken in (history().replace(GAME, LOW), history().replace(link, link.replace(HIGH, LOW) + link),
                       history().replace('class="smallusername">me', f'class="smallusername" href="/account/{RIVAL}">me')):
            self.table.return_value = broken
            with self.assertRaises(ValueError):
                self.real_recent(self.client, Mock(bot_id=BOT))
        self.table.return_value = history().replace('class="smallusername">op',
                                                    f'class="smallusername" href="/account/{OWNER}">op')
        self.assertIn("warning", self.failure(self.submit))
        self.post.assert_called_once()

    def test_malformed_receipt_is_uncertain(self):
        self.post.return_value = {"success": True, "matchid": "not-a-match"}
        self.assertEqual(self.failure(self.submit)["event"], "uncertain")
        self.replay.assert_not_called()

    def test_rejected_request_is_not_retried(self):
        self.post.side_effect = Rejected()
        self.assertEqual(self.failure(self.submit)["event"], "rejected")
        with self.assertRaises(ValueError):
            cli(ladder, "challenge", *APPLY)
        self.post.assert_called_once()

    def test_redirected_profile_preserves_receipt_until_original_profile_reconciles(self):
        self.table.side_effect = RateLimited(after=27)
        self.assertEqual(self.failure(self.submit)["event"], "submitted")
        journal = self.base / "events.jsonl"
        before = journal.read_bytes()
        self.table.side_effect = None
        with patch.object(session, "profile_redirected", return_value=True):
            for args in (SELECT, APPLY, CHECK):
                error = self.failure(cli, ladder, "challenge", *args)
                self.assertEqual(error["error_code"], "WINDOWS_PROFILE_REDIRECTED")
                self.assertEqual(journal.read_bytes(), before)
        with self.assertRaises(Uncertain):
            cli(ladder, "challenge", *SELECT)
        result = cli(ladder, "challenge", *CHECK)
        self.assertEqual((result["event"], result["match_id"]), ("verified", MID))
        self.assertTrue(result["ranked_confirmed"])
        self.post.assert_called_once()

    def test_interleaved_match_and_conflicting_version(self):
        self.table.return_value = history(GAME)
        result = self.failure(self.submit)
        self.assertEqual(result["event"], "submitted")
        self.assertFalse(result["ranked_confirmed"])
        self.table.return_value = history(version=9)
        self.assertIn("warning", self.failure(cli, ladder, "challenge", *CHECK))
        self.table.return_value = history()
        self.assertEqual(cli(ladder, "challenge", *CHECK)["event"], "verified")
        self.assertEqual(self.post.call_count, 1)

    def test_old_receipt_outside_recent_window_is_not_counted_twice(self):
        self.assertEqual(self.submit()["event"], "verified")
        self.assertEqual(self.failure(self.submit)["event"], "uncertain")
        self.assertEqual(self.failure(cli, ladder, "challenge", *CHECK)["event"], "uncertain")
        self.assertEqual(self.post.call_count, 2)

    def test_second_preview_after_opponent_upgrade_invalidates_first(self):
        cli(ladder, "challenge", BOT, HIGH)
        with patch.dict(PLAYERS, {HIGH: dict(PLAYERS[HIGH], version_id=GAME, ranked_version_id=GAME)}):
            with self.assertRaisesRegex(ValueError, "previous preview is invalid"):
                cli(ladder, "challenge", BOT, HIGH)
            with self.assertRaises(ValueError):
                cli(ladder, "challenge", BOT, HIGH, "--apply", OWNER)
        self.post.assert_not_called()

    def test_old_receipt_never_matches(self):
        challenge.ladder_control.recent.return_value = {"match_ids": [MID]}
        self.assertEqual(self.failure(self.submit)["event"], "uncertain")
        self.replay.assert_not_called()

    def test_public_finish_alone_does_not_confirm_ranking(self):
        self.table.return_value = ""
        table = MatchTable()
        table.feed(history())
        table.rows[0].update(status="已完成", game="Amazons", selfplay=False)
        self.public.return_value = {"matches": table.rows}
        result = self.failure(self.submit)
        self.assertTrue(result["finished"])
        self.assertFalse(result["ranked_confirmed"])
        self.table.return_value = history()
        self.assertEqual(cli(ladder, "challenge", *CHECK)["event"], "verified")
        self.post.assert_called_once()

    def test_pending_rate_limit_stops_without_requery(self):
        self.post.side_effect = RateLimited()
        with self.assertRaises(Uncertain):
            self.submit()
        challenge.ladder_control.recent.assert_called_once()
        self.assertEqual(self.failure(cli, ladder, "challenge", *CHECK)["event"], "uncertain")
        self.post.assert_called_once()

    def test_request_was_recorded_before_unexpected_exit(self):
        self.post.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.submit()
        self.assertEqual(self.failure(cli, ladder, "challenge", *CHECK)["event"], "uncertain")
        self.post.assert_called_once()

    def test_torn_record_blocks_submission(self):
        (self.base / "events.jsonl").write_text('{"event":', encoding="utf8")
        with self.assertRaises(ValueError):
            self.submit()
        self.post.assert_not_called()
