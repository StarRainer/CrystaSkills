"""Offline end-to-end checks for release evidence and ladder monitoring."""

import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from test_botzone import BOT, GAME, MID, VER, cli, deploy, item, matches, skill
from _botzone import RankingPage, get, ladder, leaderboard, matchlist, persistent, series, versions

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


def terminal_turns():
    # Both players move to the first empty adjacent square, then shoot back.
    b = persistent.initial_board()
    moves = []
    while True:
        k = len(moves) % 2
        step = next(((x, y, u, v) for x, y in sorted(b[k], reverse=k == 1)
                     for u in range(8) for v in range(8)
                     if max(abs(x-u), abs(y-v)) == 1 and (u, v) not in set.union(*b)), None)
        if step is None:
            return moves
        x, y, u, v = step
        b[k].remove((x, y))
        b[k].add((u, v))
        b[2].add((x, y))
        moves.append(dict(seat=k, response=dict(x0=x, y0=y, x1=u, y1=v, x2=x, y2=y)))


class PersistentTests(unittest.TestCase):
    def test_reject_stale_adapter_and_legacy_smoke(self):
        with self.assertRaises(ValueError):
            deploy.configure_protocol(b"old adapter", True, True)
        source = b"\n".join((deploy.KEEP_OFF, persistent.MARKER.encode(), deploy.ENV_MODE))
        for stored in (False, True):
            result = deploy.configure_protocol(source, True, stored)
            self.assertIn(deploy.KEEP_ON, result)
            self.assertEqual(deploy.ENV_MODE in result, stored)
        old = dict(persistent=True, simple_io=True, project=True, description="♪", checks="compiled+opening")
        self.assertFalse(deploy.preflight(old)["ready_to_submit"])
        self.assertFalse(deploy.preflight(dict(old, project=False, checks="compiled"))["ready_to_submit"])
        old["checks"] = "compiled+persistent"
        self.assertTrue(deploy.preflight(old)["ready_to_submit"])
        old["storage"] = ["asset"]
        self.assertFalse(deploy.preflight(old)["ready_to_submit"])

    def test_both_colors_continuations_and_restarts(self):
        # Check every input, including the complete position after restarting.
        runner = """
import sys
from pathlib import Path
moves = ['2 0 2 1 2 0','2 7 2 6 2 7','2 1 2 2 2 1','2 6 2 5 2 6','2 2 2 3 2 2','2 5 2 4 2 5',
         '2 3 3 3 2 3','2 4 3 4 2 4']
first = '-1 -1 -1 -1 -1 -1'
n = int(input())
prior = [input() for _ in range(2*n-1)]
seat = int(prior[0] != first)
i = 2*(n-1) + seat
assert prior == ([first] if not seat else []) + moves[:i]
assert Path('asset').is_file()
while True:
    print(moves[i])
    print('>>>BOTZONE_REQUEST_KEEP_RUNNING<<<',flush=True)
    line = sys.stdin.readline()
    if not line: break
    assert not Path('asset').exists() and line.strip() == moves[i+1]
    i += 2
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "asset").write_bytes(b"ok")
            history = persistent.smoke_session([sys.executable, "-c", runner], root, {"asset": b"ok"})
            self.assertEqual(len(history), 8)
            self.assertEqual((root / "asset").read_bytes(), b"ok")
            bad = runner.replace(persistent.MARKER, "bad")
            with self.assertRaises(ValueError):
                persistent.smoke_session([sys.executable, "-c", bad], root)

    def test_reject_unsolicited_second_move(self):
        code = ("import sys; input(); input(); "
                "print(('2 0 2 1 2 0\\n" + persistent.MARKER + "\\n')*2, end='', flush=True); "
                "sys.stdin.read()")
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "重复输出"):
            with persistent.session([sys.executable, "-c", code], Path(tmp), 3) as ask:
                ask("1\n" + persistent.FIRST + "\n")

    def test_model_and_config_must_each_be_required(self):
        assets = {"model.bin": b"x", "search.cfg": b"y"}
        for name in assets:
            code = "from pathlib import Path;raise SystemExit(not Path(" + repr(name) + ").exists())"
            with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "缺少模型或配置"):
                deploy.check_dependencies([sys.executable, "-c", code], Path(tmp), "1\n", assets)

    def test_inherit_pinned_metadata_and_block_drift(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, old, new = root / "src.py", root / "v0", root / "v1"
            src.write_text("print(1)", encoding="utf8")
            cli(deploy, "prepare", "--source", src, "--name", "Demo", "--description", "♪",
                "--simple-io", "--game", "Amazons", "--out", old)
            args = ["prepare", "--source", src, "--from-release", old, "--out", new]
            with self.assertRaises(ValueError):
                cli(deploy, *args)
            cli(deploy, "record", old, "--bot-id", BOT, "--version", 0, "--version-id", VER)
            for extra in (["--bot-id", OTHER], ["--visibility", "public"], ["--description", "wrong"]):
                with self.assertRaises(ValueError):
                    cli(deploy, *args, *extra)
            result = cli(deploy, *args)
            self.assertEqual((result["bot_id"], result["base_version_id"], result["description"],
                              result["visibility"]), (BOT, VER, "♪", "private"))
            remote = current(persistent=False, latest_extension="py36")
            with patch.object(deploy, "public_bot", return_value=remote):
                self.assertTrue(cli(deploy, "audit", new, "--author-id", OWNER)["ready_for_update"])
                remote["version_id"] = OTHER
                self.assertFalse(cli(deploy, "audit", new, "--author-id", OWNER)["ready_for_update"])
            with self.assertRaises(ValueError):
                cli(deploy, "record", new, "--bot-id", BOT, "--version", 1, "--version-id", VER)

    def test_numbered_config_and_pending(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            other = folder / "other"
            other.mkdir()
            (folder / "search.cfg").write_bytes(b"abc")
            manifest = dict(storage=deploy.describe_assets({"search.cfg": b"abc"}))
            for name in ("search (2).cfg", "search.cfg.part"):
                (other / name).write_bytes(b"abc")
                result = deploy.verify_downloads(folder, other, manifest, {"search.cfg": name})
                self.assertEqual(result["downloads_match"], name.endswith(".cfg"))
            with self.assertRaises(ValueError):
                deploy.verify_downloads(folder, other, manifest, {"search.cfg": "../search.cfg"})
            (other / "search.cfg.part").unlink()
            (other / "search.cfg").write_bytes(b"abc")
            with self.assertRaises(ValueError):
                deploy.verify_downloads(folder, other, manifest, {})
            (other / "search (2).cfg").unlink()
            (other / "search (1).cfg.crdownload").write_bytes(b"x")
            with self.assertRaises(ValueError):
                deploy.verify_downloads(folder, other, manifest, {})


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
        with patch.object(leaderboard, "public_bot", return_value=current()), \
                patch.object(leaderboard, "fetch", side_effect=[RankingPage(1), [first]]) as fetch:
            self.assertEqual(leaderboard.status(BOT)["rank"], 31)
            self.assertEqual(fetch.call_args.args[0], "/game/ranklist/" + GAME + "?page=1")
        first.copy_id = MID
        with patch.object(leaderboard, "public_bot", return_value=current()), \
                patch.object(leaderboard, "fetch", return_value=[first]), self.assertRaises(ValueError):
            leaderboard.status(BOT)
        with patch.object(leaderboard, "public_bot", return_value=current(ranked=False)), \
                patch.object(leaderboard, "fetch") as fetch:
            self.assertIsNone(leaderboard.status(BOT)["rank"])
            fetch.assert_not_called()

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

    def test_update_visibility_and_description(self):
        args = SimpleNamespace(folder=None, author_id=OWNER, selftest=None)
        settings = dict(current(), visibility="unchanged", language="rs", download_status="complete",
                        ready_to_submit=True, game="amazons", description="updated")
        with patch.object(deploy, "release_status", return_value={"created": False}), \
                patch.object(deploy, "public_bot", return_value=current()):
            result = deploy.audit(args, settings)
            self.assertFalse(result["ready_for_update"])
            self.assertIn("visibility_unpinned", result["conflicts"])
            self.assertIn("base_version_missing", result["conflicts"])
            settings.update(visibility="private", base_version_id=VER)
            result = deploy.audit(args, settings)
            self.assertTrue(result["ready_for_update"])
            self.assertTrue(result["description_change"])
            self.assertEqual((result["phase"], result["downloads"]), ("before_update", "complete"))
            settings.update(visibility="public")
            self.assertFalse(deploy.audit(args, settings)["ready_for_update"])

    def test_selfplay_not_two_results(self):
        player = f"""<div class="matchresult"><a href="/game/ranklist/{GAME}/{BOT}"></a>
            <span class="botname">Demo</span><span class="version">0</span><span class="score">1</span></div>"""
        html = f'<tr><td>today</td><td>Amazons</td><td>已完成</td><td>{player*2}<a href="/match/{MID}"></a></td></tr>'
        with patch.object(matches, "page", return_value=html):
            info = cli(matches, "list", "--bot", BOT)
            self.assertEqual(info["two_player_results"], [])
            self.assertEqual(info["selfplay_count"], 1)

    def test_audit_requires_both_seats_and_clean_actions(self):
        record = dict(created=True, bot_id=BOT, version=0, version_id=VER)
        settings = dict(current(), visibility="private", language="rs", download_status="complete",
                        ready_to_submit=True)
        args = SimpleNamespace(folder=None, author_id=OWNER, selftest=MID, pages=1, before=None)
        data, proof = row(True), replay()
        proof["turns"] = terminal_turns()
        for i, player in enumerate(proof["players"]):
            count = len(proof["turns"][i::2])
            player.update(actions=count, verdicts={"OK": count})
        with patch.object(deploy, "release_status", return_value=record), \
                patch.object(deploy, "public_bot", return_value=current()), \
                patch.object(deploy, "for_version", return_value={"matches": [data]}), \
                patch.object(matchlist, "analyze", return_value=proof), patch.object(matchlist, "page"):
            result = deploy.audit(args, settings)
            self.assertEqual(result["runtime"], "passed")
            self.assertFalse(result["ready_for_update"])
            self.assertEqual(result["compilation_evidence"], "inferred_from_play")
            proof["turns"] = terminal_turns()
            proof["turns"][-1]["response"] = "0 0 0 0 0 0"
            self.assertEqual(deploy.audit(args, settings)["runtime"], "failed")
            proof["turns"] = terminal_turns()
            proof["players"][1]["verdicts"] = {"TLE": 1}
            self.assertEqual(deploy.audit(args, settings)["runtime"], "failed")
            data["players"][1]["version"] = 2
            with self.assertRaises(ValueError):
                deploy.audit(args, settings)
            args.selftest = None
            args.author_id = OTHER
            self.assertIn("author_id", deploy.audit(args, settings)["conflicts"])


class LadderTests(unittest.TestCase):
    def test_watch_resume_dedup_and_manual_classification(self):
        with TemporaryDirectory() as tmp, patch.object(ladder, "status", side_effect=[
                current(), current(score=1010), current(version_id=OTHER, ranked_version_id=OTHER)]), \
                patch.object(ladder, "for_version", return_value=dict(matches=[row()], scanned=1,
                             sources=[], next_before=None)), patch.object(matchlist, "page"), \
                patch.object(matchlist, "analyze", return_value=replay()) as analyze:
            folder = Path(tmp) / "log"
            args = ["watch", BOT, "--out", folder]
            cli(ladder_cli, *args)
            cli(ladder_cli, *args, "--resume")
            self.assertEqual(analyze.call_count, 1)
            report = cli(ladder_cli, "report", folder)
            self.assertEqual(report["score_delta"], 10)
            self.assertEqual(report["ranked"]["total"]["games"], 0)
            self.assertEqual(report["by_kind"], {"unknown": 1})
            report = cli(ladder_cli, "report", folder, "--ranked-id", MID)
            self.assertEqual(report["ranked"]["first"]["wins"], 1)
            for extra in (["--ranked-id", BOT], ["--ranked-id", MID, "--unranked-id", MID]):
                with self.assertRaises(ValueError):
                    cli(ladder_cli, "report", folder, *extra)
            with self.assertRaises(ValueError):
                cli(ladder_cli, *args, "--resume")
            self.assertEqual(ladder.read_state(folder)["samples"][-1]["score"], 1010)

    def test_dont_count_selfplay_and_bad_scores(self):
        with TemporaryDirectory() as tmp, patch.object(ladder, "status", return_value=current()), \
                patch.object(ladder, "for_version", return_value=dict(matches=[row(True)], scanned=1,
                             sources=[], next_before=None)):
            folder = Path(tmp) / "log"
            cli(ladder_cli, "watch", BOT, "--out", folder)
            with self.assertRaises(ValueError):
                cli(ladder_cli, "report", folder, "--ranked-id", MID)
        bad = replay()
        bad["players"][0]["score"] = 1
        with patch.object(matchlist, "page"), patch.object(matchlist, "analyze", return_value=bad):
            with self.assertRaises(ValueError):
                ladder.game_summary(row(), current())

    def test_rate_limit_first_failure_and_retry(self):
        with TemporaryDirectory() as tmp, patch.object(ladder, "status", return_value=current()), \
                patch.object(ladder, "for_version", return_value=dict(matches=[row(), row()], scanned=2,
                             sources=[], next_before=None)), patch.object(matchlist, "page") as page:
            page.side_effect = ladder.RateLimited("429")
            directory = Path(tmp) / "watch"
            args = ["watch", BOT, "--out", directory]
            with self.assertRaises(ladder.RateLimited):
                cli(ladder_cli, *args)
            page.assert_called_once()
            self.assertFalse(directory.exists())
            page.side_effect = None
            page.return_value = 'playerNames = [{"name":"x"}]\n_rawLogJSON = [null]'
            self.assertEqual(cli(ladder_cli, *args)["unverified"], [MID])
            proof = replay()
            proof["players"][1]["verdicts"] = {"TLE": 1}
            with patch.object(matchlist, "analyze", return_value=proof):
                cli(ladder_cli, *args, "--resume")
            result = ladder.report(directory, [MID])
            self.assertEqual(result["anomalies"], [MID])
            self.assertEqual(result["ranked"]["total"]["wins"], 1)
            path = directory / "ladder.jsonl"
            records = path.read_text(encoding="utf8").splitlines()
            for field, bad in (("seat", 2), ("result", "victory")):
                last = json.loads(records[-1])
                last["games"][0][field] = bad
                path.write_text(records[0] + "\n" + json.dumps(last) + "\n", encoding="utf8")
                with self.assertRaises(ValueError):
                    ladder.read_state(directory)

    def choose(self, strategy, rank=31, total=65, unavailable=(), own=(), *args):
        # Synthetic tied scores exercise positional selection and the real public parser.
        def read(path):
            if path.endswith("/" + BOT):
                raise RankingPage((rank - 1) // 30)
            page = int(path.split("page=")[1])
            start = page * 30 + 1
            html = f'<a href="/game/ranklist/{GAME}?page={(total-1)//30}">&raquo;</a>'
            for n in range(start, min(total+1, start+30)):
                bid = BOT if n == rank else f"{n:024x}"
                owner = OWNER if n == rank or n in own else OTHER
                copy = VER if n == rank else f"{n+100:024x}"
                html += f"""<tr data-botid="{bid}"><td>{n}</td><td itemprop="name">X</td>
                    <td itemprop="author"><a href="/account/{owner}">Y</a></td><td>1000</td>
                    <td>note</td><td itemprop="version">0</td>
                    <td><button class="btnCopyID" onclick="Botzone.copy('{copy}')"></button></td></tr>"""
            return html

        def live(bid):
            n = int(bid, 16)
            return current(bot_id=bid, author_id=OTHER, version_id=f"{n+100:024x}", disabled=n in unavailable)

        with patch.object(leaderboard, "public_bot", return_value=current(rank=rank)), \
                patch.object(ladder, "public_bot", side_effect=live) as lookup, \
                patch("_botzone.catalog.page", side_effect=read) as fetch:
            result = cli(ladder_cli, "plan", BOT, "--strategy", strategy, *args)
            self.assertEqual(result["created_games"], 0)
            self.assertEqual(result["strategy"], strategy)
            self.assertLessEqual(fetch.call_count, 3)
            return result, lookup

    def test_four_strategies_and_pagination(self):
        for choice, mine, wanted in (("highest", 31, 1), ("lowest", 31, 65),
                                     ("above", 31, 30), ("below", 30, 31), ("above", 35, 34)):
            with self.subTest(strategy=choice, rank=mine):
                result, lookup = self.choose(choice, mine)
                self.assertEqual([c["rank"] for c in result["candidates"]], [wanted])
                lookup.assert_called_once_with(f"{wanted:024x}")

    def test_no_adjacent_substitution(self):
        for choice, rank in (("above", 1), ("below", 65)):
            result, lookup = self.choose(choice, rank)
            self.assertEqual(result["candidates"], [])
            self.assertIn("reason", result)
            lookup.assert_not_called()
        self.assertFalse(self.choose("above", own=(30,))[0]["candidates"])
        self.assertFalse(self.choose("below", unavailable=(32,))[0]["candidates"])

    def test_plan_filters_and_localai_preview(self):
        result, lookup = self.choose("highest", 1, 65, (), (), "--target", "999")
        self.assertTrue(result["target_reached"])
        lookup.assert_not_called()
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "plan.json"
            plan, _ = self.choose("highest", 1, 65, (3,), (2,), "--out", out)
            self.assertEqual([c["rank"] for c in plan["candidates"]], [4])
            args = SimpleNamespace(ladder_plan=out, account=OWNER, start=1, version=None)
            live = current(author_id=OTHER, bot_id=f"{4:024x}", version_id=f"{104:024x}")
            with patch.object(series, "public_bot", return_value=live):
                self.assertEqual(series.ladder_roster(args, current())[0]["copy_id"], live["version_id"])
                live["version_id"] = VER
                with self.assertRaises(ValueError):
                    series.ladder_roster(args, current())
        result, _ = self.choose("lowest", 65, 65, (63,), (64,), "--limit", "2")
        self.assertEqual([c["rank"] for c in result["candidates"]], [62, 61])
