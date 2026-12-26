"""Exercise the public data CLI with offline HTML and temporary downloads."""

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cli_helpers import BOT, GAME, MID, VER, cli, skill
from _botzone import RateLimited, matchdata, matchlist

matches = skill("matches")

FIRST, SECOND, THIRD, OTHER = (c * 24 for c in "1234")
INFO = dict(game="Amazons", game_id=GAME, versions=[{}, {}])
PLAYERS = [{"name": "[A]Demo", "id": VER, "imgid": f"/avatar/{OTHER}.png"}, {"name": "Guest"}]
LOG = [
    {"output": {"command": "request", "content": {"0": ["start"], "1": "start"}, "display": {"board": 7}}},
    {"0": {"response": [4, 5], "time": 89, "verdict": "OK", "debug": "do not run me", "memory": 4096},
     "1": {"verdict": "TLE", "response": None}},
    {"output": {"command": "finish", "content": {"0": 2, "1": 0}, "display": {"reason": "timeout"}}},
]


def replay(mid=MID, *, players=PLAYERS, log=LOG):
    return (f"matchID = '{mid}';\nvar playerNames = {json.dumps(players)};\n"
            f"initdata = {json.dumps({'seed': 1})};\nglobaldata = ['private'];\n"
            f"var _rawLogJSON = {json.dumps(log)};\nalert('do not run me');")


def row(mid, bot=BOT, version=0):
    return f"""<tr><td>today</td><td>Amazons</td><td>已完成</td><td>
    <div class="matchresult botblock"><div class="score">2</div>
    <a class="smallusername">A</a><a class="botname">Demo <span class="version">{version}</span></a>
    <a href="/game/ranklist/{GAME}/{bot}"></a></div>
    <div class="matchresult"><div class="score">0</div><a class="username">Guest</a></div>
    </td><td><a href="/match/{mid}">Replay</a></td></tr>"""


def more(mid):
    return f'<a href="/globalmatchlist?game={GAME}&amp;startid={mid}">Next</a>'


class MatchTests(unittest.TestCase):
    def setUp(self):
        context = patch.object(matches, "page")
        self.addCleanup(context.stop)
        self.page = context.start()
        block = patch("_botzone.build_opener", side_effect=AssertionError("unexpected network"))
        self.addCleanup(block.stop)
        block.start()

    def test_bad_arguments_and_old_commands_need_no_network(self):
        cases = [("stats",), ("report", "--ids", MID), ("replay", MID), ("detail", MID, "--turns"),
                 ("detail", MID, "--debug"), ("detail", "../file"), ("list", "bot", "name"),
                 ("list", "bot", BOT, "-1"), ("list", "bot", BOT, "--version", "-1"),
                 ("list", "bot", BOT, "--version", 0, "--version", 1), ("list", "game", "A", "--version", 1),
                 ("list", "--before", "bad"), ("list", "--pages", 1), ("list", "game"), ("list", "bot"),
                 ("list", "--version", 1), ("download", "."), ("download", ".", MID, "../bad")]
        for case in cases:
            with self.subTest(case=case), patch("sys.stderr", io.StringIO()), patch("sys.stdout", io.StringIO()) as out:
                with self.assertRaises(SystemExit) as error:
                    cli(matches, *case)
                self.assertEqual(error.exception.code, 2)
                self.assertTrue(json.loads(out.getvalue())["error"])
        self.page.assert_not_called()

    def test_public_page_and_mid_page_continuation(self):
        ids = [f"{n:024x}" for n in range(15, 0, -1)]
        self.page.return_value = "".join(row(mid) for mid in ids)
        data = cli(matches, "list")
        self.page.assert_called_once_with("/globalmatchlist")
        self.assertEqual((data["returned"], data["next_before"]), (10, ids[9]))
        self.assertNotIn("two_player_results", data)
        self.page.return_value = "".join(row(mid) for mid in ids[9:])
        tail = cli(matches, "list", "--before", data["next_before"])
        self.assertEqual([r["match_id"] for r in tail["matches"]], ids[10:])
        self.assertIsNone(tail["next_before"])

    def test_localized_status_and_original_label(self):
        for label, expected in [("已完成", "finished"), ("Finished", "finished"), ("Completed", "finished"),
                                ("进行中", "running"), ("Other", "unknown")]:
            with self.subTest(label=label):
                self.page.return_value = row(MID).replace("已完成", label)
                record, = cli(matches, "list")["matches"]
                self.assertEqual((record["status"], record["raw_status"]), (expected, label))
                self.assertTrue(record["source"].endswith("/match/" + MID))

    def test_game_pages_and_repeated_cursor(self):
        self.page.side_effect = [row(THIRD) + more(THIRD), row(THIRD) + row(SECOND) + more(THIRD)]
        with patch.object(matches, "select_game", return_value=INFO) as game:
            data = cli(matches, "list", "game", "亚马逊棋", 4)
        game.assert_called_once_with("亚马逊棋")
        self.assertEqual([r["match_id"] for r in data["matches"]], [THIRD, SECOND])
        self.assertEqual(data["stop_reason"], "repeated_cursor")
        self.assertIsNone(data["next_before"])
        self.page.assert_called_with(f"/globalmatchlist?startid={THIRD}&game={GAME}")

    def test_bot_version_matches_same_player(self):
        self.page.side_effect = [row(THIRD, bot=OTHER) + row(SECOND, version=1) + more(SECOND), row(FIRST)]
        with patch.object(matches, "details", return_value=INFO) as bot:
            data = cli(matches, "list", "bot", BOT, 5, "--version", 0)
        bot.assert_called_once_with(BOT, private=False)
        self.assertEqual((data["scanned"], data["returned"]), (3, 1))
        self.assertEqual(data["matches"][0]["match_id"], FIRST)
        self.assertEqual(data["matches"][0]["players"][0]["version"], 0)
        self.assertEqual(data["matches"][0]["date"], "today")
        self.assertIsNone(matchlist.result_for([{"score": 1}] * 3, 0))

    def test_sparse_bot_and_rate_limit_preserve_cursor(self):
        html = row(THIRD, bot=OTHER) + more(THIRD)
        partial = matchlist.recent(1, lambda _: html, bot=BOT, pages=1)
        self.assertEqual((partial["next_before"], partial["stop_reason"]), (THIRD, "scan_limit"))
        self.page.side_effect = [html, RateLimited("wait 10")]
        data = cli(matches, "list")
        self.assertEqual((data["next_before"], data["warning"]), (THIRD, "wait 10"))
        self.assertEqual(data["stop_reason"], "rate_limited")

    def test_interrupted_list_keeps_verified_rows_and_resume_point(self):
        self.page.side_effect = [row(THIRD) + more(THIRD), ValueError("timeout")]
        data = cli(matches, "list")
        self.assertEqual((data["returned"], data["next_before"], data["stop_reason"]), (1, THIRD, "interrupted"))
        self.assertEqual(data["warning"], "timeout")
        self.page.side_effect = [ValueError("timeout")]
        with self.assertRaisesRegex(ValueError, "timeout"):
            cli(matches, "list")

    def test_duplicate_evidence_does_not_assign_wrong_version(self):
        self.page.side_effect = [replay(), row(MID) + row(MID, version=1)]
        data = cli(matches, "detail", MID)
        self.assertIsNone(data["players"][0]["version"])
        self.assertEqual(data["players"][0]["display_name"], "[A]Demo")
        self.assertIn("warning", data)

    def test_full_log_including_simultaneous_actions_and_metadata(self):
        self.page.side_effect = [replay(log=json.dumps(LOG)), row(MID)]
        data = cli(matches, "detail", MID)
        self.assertEqual((data["match_id"], data["game"], data["date"]), (MID, "Amazons", "today"))
        self.assertEqual(data["log"], LOG)
        self.assertEqual(data["initdata"], {"seed": 1})
        self.assertNotIn("globaldata", data)
        self.assertNotIn("actions", data)
        self.assertEqual(data["players"][0], dict(seat=0, name="Demo", display_name="[A]Demo", author="A", player_id=VER,
                                                 account_id=OTHER, bot_id=BOT, version=0, score=2))
        self.assertNotIn("time", data["log"][1]["1"])
        self.assertEqual(data["log"][1]["1"]["verdict"], "TLE")
        self.page.assert_called_with("/globalmatchlist?startid=" + format(int(MID, 16) + 1, "024x"))

    def test_other_match_or_missing_index_never_supplies_metadata(self):
        people = PLAYERS + [{"name": "P3"}]
        log = [{"2": {"response": {"move": "x"}}}, LOG[-1]]
        for second in [row(SECOND), ValueError("timeout")]:
            with self.subTest(second=second):
                self.page.side_effect = [replay(players=people, log=log), second]
                data = cli(matches, "detail", MID)
                self.assertEqual(data["log"], log)
                self.assertEqual(len(data["players"]), 3)
                self.assertIsNone(data["game"])
                self.assertEqual(data["status"], "finished")
                self.assertIsNone(data["raw_status"])
                self.assertIsNone(data["players"][2]["score"])
                self.assertIn("warning", data)
        self.page.side_effect = [replay(), row(MID).replace("Demo", "Other")]
        data = cli(matches, "detail", MID)
        self.assertIsNone(data["players"][0]["bot_id"])
        self.assertIn("warning", data)

    def test_bad_or_incomplete_replays_fail_closed(self):
        for html in [replay(SECOND), "login", replay(log=LOG[:-1]), replay(log=[{"2": {}}, LOG[-1]]),
                     replay(log=[{"0": "x"}, LOG[-1]]), replay(log="broken"), replay(players=[])]:
            with self.subTest(html=html[:30]), self.assertRaises(ValueError):
                self.page.return_value = html
                cli(matches, "detail", MID)

    def test_localized_system_errors_do_not_become_cli_diagnostics(self):
        self.page.side_effect = [row(THIRD) + more(THIRD), OSError("连接中断")]
        result = cli(matches, "list")
        self.assertEqual(result["warning"], "Could not read the next page of matches.")
        with TemporaryDirectory() as tmp:
            blocked = Path(tmp) / "已有文件"
            blocked.touch()
            failure, = cli(matches, "download", blocked, MID)["failures"]
            self.assertIn("download directory", failure["reason"])
            self.assertTrue(failure["reason"].isascii())
            self.page.side_effect = [replay(), row(MID)]
            with patch.object(matchdata, "save_new", side_effect=PermissionError("拒绝访问")):
                failure, = cli(matches, "download", tmp, MID)["failures"]
            self.assertEqual(failure["stage"], "save")
            self.assertEqual(failure["reason"], "Could not read or save the replay (PermissionError).")

    def test_cached_warning_stays_in_the_original_file(self):
        with TemporaryDirectory() as tmp:
            self.page.side_effect = [replay(), row(MID)]
            data = cli(matches, "detail", MID)
            data["warning"] = "旧版警告"
            path = Path(tmp) / (MID + ".json")
            original = json.dumps(data, ensure_ascii=False).encode("utf8")
            path.write_bytes(original)
            warning, = cli(matches, "download", tmp, MID)["warnings"]
            self.assertIn("existing replay contains a warning", warning["reason"])
            self.assertEqual(path.read_bytes(), original)

    def test_download_matches_detail_and_skips_existing_files(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new folder"
            self.page.side_effect = [replay(), row(MID), replay(), row(MID) + row(SECOND), replay(SECOND)]
            data = cli(matches, "detail", MID)
            result = cli(matches, "download", dest, MID, SECOND, MID)
            self.assertEqual(result["downloaded_ids"], [MID, SECOND])
            self.assertEqual(result["duplicates"], 1)
            self.assertEqual(self.page.call_count, 5)
            self.assertEqual(json.loads((dest / (MID + ".json")).read_text(encoding="utf8")), data)
            custom = dest / (FIRST + ".json")
            custom.write_bytes(b"do not overwrite")
            self.page.reset_mock()
            again = cli(matches, "download", dest, FIRST, MID)
            self.assertEqual(again["skipped_ids"], [MID])
            self.assertEqual(again["existing_check"], "local_structure")
            self.assertEqual((again["skipped"], again["failed"]), (1, 1))
            failure, = again["failures"]
            self.assertEqual((failure["match_id"], failure["stage"]), (FIRST, "existing"))
            self.page.assert_not_called()
            self.assertEqual(custom.read_bytes(), b"do not overwrite")

    def test_download_uses_same_status_and_source_as_list_and_detail(self):
        self.page.side_effect = [row(MID), replay(), row(MID), replay(), row(MID)]
        listed, = cli(matches, "list")["matches"]
        detail = cli(matches, "detail", MID)
        with TemporaryDirectory() as tmp:
            cli(matches, "download", tmp, MID)
            saved = json.loads((Path(tmp) / (MID + ".json")).read_text(encoding="utf8"))
        for record in (listed, detail, saved):
            self.assertEqual(record["status"], "finished")
            self.assertEqual(record["raw_status"], "已完成")
            self.assertEqual(record["source"], listed["source"])
        self.assertEqual(saved, detail)

    def test_local_validation_checks_id_source_seats_log_and_score(self):
        self.page.side_effect = [replay(), row(MID)]
        data = cli(matches, "detail", MID)
        self.page.reset_mock()
        p, q = data["players"]
        changes = [dict(match_id=FIRST), dict(source=data["source"].replace(MID, FIRST)),
                   dict(status="running"), dict(players=[q, p]), dict(players=[dict(p, score=0), q]),
                   dict(log=[]), dict(log=LOG[:-1]), dict(log=[{"9": {}}, LOG[-1]]), dict(players=[])]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / (MID + ".json")
            for fields in changes:
                with self.subTest(fields=fields):
                    original = json.dumps({**data, **fields}).encode()
                    path.write_bytes(original)
                    result = cli(matches, "download", tmp, MID)
                    self.assertEqual((result["failed"], result["skipped"]), (1, 0))
                    self.assertEqual(result["failures"][0]["stage"], "existing")
                    self.assertEqual(path.read_bytes(), original)
        self.page.assert_not_called()

    def test_invalid_local_data_cannot_break_the_batch_receipt(self):
        self.page.side_effect = [replay(), row(MID)]
        data = cli(matches, "detail", MID)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / (MID + ".json")
            for fields in [dict(warning=float("nan")), dict(warning="\ud800"), dict(initdata=float("inf")),
                           dict(warning={"unexpected": "object"})]:
                with self.subTest(fields=fields):
                    path.write_text(json.dumps({**data, **fields}), encoding="ascii")
                    result = cli(matches, "download", tmp, MID)
                    self.assertEqual((result["failed"], result["skipped"]), (1, 0))
                    json.dumps(result, allow_nan=False, ensure_ascii=False).encode("utf8")

    def test_concurrent_incomplete_file_is_a_failure(self):
        def racing_save(path, data):
            path.write_bytes(b"{")
            raise FileExistsError

        with TemporaryDirectory() as tmp, patch.object(matchdata, "save_new", side_effect=racing_save):
            self.page.side_effect = [replay(), row(MID)]
            result = cli(matches, "download", tmp, MID)
            self.assertEqual((result["failed"], result["skipped"]), (1, 0))
            self.assertEqual((Path(tmp) / (MID + ".json")).read_bytes(), b"{")

    def test_cli_exit_code_and_receipt(self):
        def invoke(directory, code, *ids):
            cmd = [sys.executable, "-I", "-B", "-X", "utf8", matches.__file__, "download", str(directory), *ids]
            proc = subprocess.run(cmd, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, code, proc.stderr)
            return json.loads(proc.stdout)

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.page.side_effect = [replay(), row(MID)]
            cli(matches, "download", root, MID)
            good = root / (MID + ".json")
            broken = root / (FIRST + ".json")
            broken.write_bytes(b'{"x":')
            (root / (SECOND + ".json")).mkdir()
            self.assertEqual(invoke(root, 0, MID, MID)["skipped"], 1)
            mixed = invoke(root, 1, MID, FIRST)
            self.assertEqual((mixed["failed"], mixed["skipped_ids"]), (1, [MID]))
            self.assertEqual(invoke(root, 1, FIRST, SECOND)["failed"], 2)
            self.assertEqual(invoke(good, 1, FIRST, MID)["failed"], 2)
            self.assertIn("error", invoke(root / "new", 2, MID, "bad-id"))
            self.assertFalse((root / "new").exists())
            self.assertEqual(broken.read_bytes(), b'{"x":')

    def test_failures_do_not_leave_partial_json_or_prevent_next_match(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.page.side_effect = ["unavailable", replay(SECOND), row(SECOND)]
            result = cli(matches, "download", dest, MID, SECOND)
            self.assertEqual(result["failures"][0]["match_id"], MID)
            self.assertEqual(result["downloaded_ids"], [SECOND])
            self.assertEqual(list(dest.iterdir()), [dest / (SECOND + ".json")])

    def test_rate_limit_stops_and_reports_unattempted_ids(self):
        with TemporaryDirectory() as tmp:
            self.page.side_effect = RateLimited("wait")
            result = cli(matches, "download", tmp, FIRST, SECOND, THIRD)
            self.assertEqual(result["failed"], 1)
            self.assertEqual(result["pending_ids"], [SECOND, THIRD])
            self.page.assert_called_once()

    def test_non_file_target_is_not_a_successful_skip(self):
        with TemporaryDirectory() as tmp:
            existing = Path(tmp) / (FIRST + ".json")
            existing.mkdir()
            result = cli(matches, "download", tmp, FIRST)
            self.page.assert_not_called()
            self.assertEqual((result["failed"], result["skipped"]), (1, 0))
            self.assertTrue(existing.is_dir())

    def test_publish_never_overwrites_or_exposes_partial_files(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "sample.json"
            with patch.object(os, "rename" if os.name == "nt" else "link", side_effect=OSError("disk full")), \
                    self.assertRaises(OSError):
                matchdata.save_new(path, b"first")
            self.assertFalse(list(path.parent.iterdir()))
            with patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
                matchdata.save_new(path, b"partial")
            self.assertFalse(list(path.parent.iterdir()))
            path.write_bytes(b"original")
            with self.assertRaises(FileExistsError):
                matchdata.save_new(path, b"second")
            self.assertEqual(path.read_bytes(), b"original")
            self.assertEqual(list(path.parent.iterdir()), [path])
