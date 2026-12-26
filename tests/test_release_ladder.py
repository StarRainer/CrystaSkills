"""Offline end-to-end checks for version metadata and legacy ladder reports."""

import json
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from test_botzone import BOT, GAME, MID, VER, cli, item, matches, skill
from _botzone import RankingPage, get, leaderboard, matchlist, versions

ladder_cli = skill("ladder")
OWNER = "1" * 24
OTHER = "2" * 24


def current(**changes):
    base = dict(bot_id=BOT, game="Amazons", game_id=GAME, name="Demo", author="Author", author_id=OWNER,
                version=0, version_id=VER, ranked_version_id=VER, ranked_version=0, score=1000, rank=2,
                description="♪", latest_extension="rs", simple_io=True, persistent=True, open_source=False,
                ranked=True, deleted=False, disabled=False)
    return {**base, **changes}


def row(selfplay=False):
    p = dict(bot_id=BOT, seat=0, version=0, name="Demo", author="Author", score=2)
    q = dict(p, seat=1, score=0, bot_id=BOT if selfplay else OTHER)
    return dict(match_id=MID, game="Amazons", status="已完成", date="today", selfplay=selfplay,
                players=[p, q], source="url")


def replay():
    p = dict(seat=0, actions=3, name="[Author]Demo", verdicts={"OK": 3}, max_ms=700,
             player_id=None, account_id=OWNER, score=2)
    return dict(players=[p, dict(p, seat=1, score=0)])


class PublicTests(unittest.TestCase):
    def test_only_expected_anonymous_location(self):
        path = "/game/ranklist/" + GAME
        location = path + "?page=22#" + BOT
        for target in (location, "https://example.test" + location, location + "x",
                       path + "?page=1#" + VER, "/mybots"):
            with patch("_botzone.build_opener") as opener, patch("_botzone.time.sleep"):
                stream = BytesIO()
                opener.return_value.open.side_effect = HTTPError(
                    "url", 302, "redirect", {"Location": target}, stream)
                with self.assertRaises(RankingPage if target == location else ValueError):
                    get(path + "/" + BOT)
                self.assertTrue(stream.closed)
                self.assertEqual(opener.return_value.open.call_count, 1)
                self.assertFalse(opener.return_value.open.call_args.args[0].has_header("Cookie"))

    def test_rank_lookup_and_conflicts(self):
        first = item(31)
        first.bot_id, first.author_id, first.copy_id = BOT, OWNER, VER
        with patch.object(leaderboard, "public_bot", return_value=current(history=[(VER, False)])), \
                patch.object(leaderboard, "fetch", side_effect=[RankingPage(1), [first]]) as fetch:
            self.assertEqual(leaderboard.status(BOT)["rank"], 31)
            self.assertEqual(fetch.call_args.args[0], "/game/ranklist/" + GAME + "?page=1")
        first.copy_id = MID
        with patch.object(leaderboard, "public_bot", return_value=current(history=[(VER, False)])), \
                patch.object(leaderboard, "fetch", return_value=[first]), self.assertRaises(ValueError):
            leaderboard.status(BOT)
        with patch.object(leaderboard, "public_bot", return_value=current(ranked=False, history=[(VER, False)])), \
                patch.object(leaderboard, "fetch") as fetch:
            self.assertIsNone(leaderboard.status(BOT)["rank"])
            fetch.assert_not_called()

    def test_ranked_version_always_matches_history(self):
        def details(bot_id, include_history):
            self.assertTrue(include_history)
            return current(version=1, history=[(MID, False), (VER, False)])

        row = item(1)
        row.bot_id, row.author_id = BOT, OWNER
        with patch.object(leaderboard, "public_bot", side_effect=details), \
                patch.object(leaderboard, "fetch", return_value=[row]):
            for n, copy in ((0, VER), (0, GAME), (2, GAME), (-1, VER), (1, MID)):
                row.cells[5], row.copy_id = str(n), copy
                with self.assertRaises(ValueError):
                    cli(ladder_cli, "status", BOT)
            for n, copy in enumerate((MID, VER)):
                row.cells[5], row.copy_id = str(n), copy
                info = cli(ladder_cli, "status", BOT)
                self.assertEqual(info["latest_on_ladder"], n == 1)
                self.assertNotIn("history", info)

    def test_allowlist_and_unavailable_metadata(self):
        raw = dict(_id=BOT, game=dict(_id=GAME, name="Amazons"), name="Demo", user=dict(_id=OWNER, name="A"),
                   globaldata="private", versions=[dict(_id=VER, disabled=False)], score=0, deleted=False,
                   ranked=False, simpleio=True, enable_keep_running=True, opensource=False, desc="♪")
        with patch.object(versions, "page", return_value=json.dumps(dict(success=True, bot=raw))):
            info = versions.public_bot(BOT)
            self.assertNotIn("private", json.dumps(info))
            self.assertIs(info["persistent"], True)
        del raw["opensource"]
        with patch.object(versions, "page", return_value=json.dumps(dict(success=True, bot=raw))):
            with self.assertRaises(ValueError):
                versions.public_bot(BOT)

    def test_conflicting_opponent_and_malformed_evidence(self):
        proof = replay()
        proof["players"][1]["player_id"] = VER
        with patch.object(matchlist, "analyze", return_value=proof), patch.object(matchlist, "page"):
            with self.assertRaises(ValueError):
                matchlist.verify_replay(row(), current())
        finish = dict(output=dict(command="finish", content={"0": 2, "1": 0}, display=dict(error="invalid")))
        html = 'playerNames = [{"name":"p","id":"broken"}, {"name":"q"}]\n_rawLogJSON = '
        with self.assertRaises(ValueError):
            matchlist.analyze(html + json.dumps([{"0": "TLE"}, finish]), MID)
        result = matchlist.analyze(html + json.dumps([{"0": {"verdict": "OK"}}, finish]), MID)
        self.assertTrue(result["malformed_identity"])
        self.assertTrue(result["judge_error"])

    def test_selfplay_not_two_results(self):
        player = f"""<div class="matchresult"><a href="/game/ranklist/{GAME}/{BOT}"></a>
            <span class="botname">Demo</span><span class="version">0</span><span class="score">1</span></div>"""
        html = f'<tr><td>today</td><td>Amazons</td><td>已完成</td><td>{player*2}<a href="/match/{MID}"></a></td></tr>'
        with patch.object(matches, "page", return_value=html):
            info = cli(matches, "list", "--bot", BOT)
            self.assertEqual(info["two_player_results"], [])
            self.assertEqual(info["selfplay_count"], 1)


    def test_exact_neighbor_across_pages_uses_rank_even_on_a_tie(self):
        mine = item(31)
        mine.bot_id, mine.author_id, mine.copy_id = BOT, OWNER, VER
        rows = [item(i) for i in range(1, 31)]
        with patch.object(leaderboard, "public_bot", return_value=current(history=[(VER, False)])), \
                patch.object(leaderboard, "select_game", return_value={"game_id": GAME}), \
                patch.object(leaderboard, "fetch", side_effect=[RankingPage(1), [mine], rows, [mine]]):
            result = cli(ladder_cli, "status", BOT)
            self.assertEqual(result["rank"], 31)
            prev = cli(ladder_cli, "board", GAME, 30, 30)["bots"]
            self.assertEqual([(p["rank"], p["score"]) for p in prev], [(30, result["score"])])
            with self.assertRaises(ValueError):
                cli(ladder_cli, "board", GAME, 32, 32)

    def test_mismatched_replay_scores(self):
        bad = replay()
        bad["players"][0]["score"] = 1
        with patch.object(matchlist, "page"), patch.object(matchlist, "analyze", return_value=bad):
            with self.assertRaises(ValueError):
                matchlist.verify_replay(row(), current())


class LegacyReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ladder.jsonl"
        self.args = ("report", "--ladder", self.path.parent)
        self.game = dict(kind="unknown", seat=0, opponent=OTHER, result="win", match_id=MID,
                         bot_id=BOT, version_id=VER, verdicts={"OK": 1}, opponent_verdicts={"OK": 2})
        self.records = [
            dict(schema=1, seq=1, sample=current(), games=[self.game], unverified={}),
            dict(schema=1, seq=2, sample=current(score=1010, rank=1), games=[], unverified={})]

    def save(self):
        content = "".join(json.dumps(r) + "\n" for r in self.records).encode()
        self.path.write_bytes(content)
        return content

    def test_offline_read_only_and_manual_classification(self):
        self.game["opponent_verdicts"] = {"TLE": 1}
        original = self.save()
        with patch("_botzone.build_opener", side_effect=AssertionError("Unexpected network access")):
            report = cli(matches, *self.args)
            self.assertEqual((report["score_delta"], report["places_gained"]), (10, 1))
            self.assertEqual(report["ranked"]["total"]["games"], 0)
            self.assertEqual(report["by_kind"], {"unknown": 1})
            report = cli(matches, *self.args, "--ranked-id", MID)
            self.assertEqual(report["ranked"]["first"]["wins"], 1)
            self.assertEqual(report["anomalies"], [MID])
            report = cli(matches, *self.args, "--unranked-id", MID)
            self.assertEqual(report["by_kind"], {"unranked": 1})
            self.assertEqual(report["ranked"]["total"]["games"], 0)
            for extra in (["--ranked-id", BOT], ["--ranked-id", MID, "--unranked-id", MID]):
                with self.assertRaises(ValueError):
                    cli(matches, *self.args, *extra)
        self.assertEqual(self.path.read_bytes(), original)

    def test_selfplay_and_malformed_evidence(self):
        self.game.update(kind="selfplay")
        self.save()
        with self.assertRaises(ValueError):
            cli(matches, *self.args, "--ranked-id", MID)
        self.game.update(kind="unknown")
        for change in (dict(seat=2), dict(result="victory"), dict(version_id=OTHER), dict(opponent=BOT)):
            with self.subTest(change=change), patch.dict(self.game, change), self.assertRaises(ValueError):
                self.save()
                cli(matches, *self.args)
        self.path.write_bytes(self.save().rstrip())
        with self.assertRaises(ValueError):
            cli(matches, *self.args)
        self.records[1]["sample"] = current(version_id=OTHER, ranked_version_id=OTHER)
        self.save()
        with self.assertRaises(ValueError):
            cli(matches, *self.args)

    def test_reject_mixed_sources_and_options(self):
        with patch("sys.stderr", StringIO()):
            for options in (("--ids", MID, "--ranked-id", MID), ("--series", ".", "--unranked-id", MID),
                            ("--ladder", ".", "--ids", MID), ("--ladder", ".", "--out", "new")):
                with self.subTest(options=options), self.assertRaises(SystemExit):
                    cli(matches, "report", *options)
