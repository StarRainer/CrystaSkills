"""End-to-end tests of report selection, score and verdict handling, and export."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/botzone/scripts"))
import matches
from _botzone import report, series

ACCOUNT, COPY = "a" * 24, "b" * 24
BOT = dict(name="Demo", author="author", copy_id=COPY, version=4, rank=1)


def command(*args):
    with patch.object(sys, "argv", ["matches.py", "report", *map(str, args)]):
        return matches.main()


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "run"
        self.cache = self.folder / "replays"
        self.out = self.root / "summary"
        self.plan = {"schema": 1, "game": "Amazons", "opponents": [BOT], "account_id": ACCOUNT, "pairs": 3}
        self.folder.mkdir()
        (self.folder / "lineup.json").write_text(json.dumps(self.plan), encoding="utf8")
        series.append(self.folder, "plan", sha256=series.fingerprint_plan(self.folder))
        self.cache.mkdir()
        self.args = ["--series", self.folder, "--offline"]
        block = patch.object(report, "page", side_effect=AssertionError("unexpected network request"))
        block.start()
        self.addCleanup(block.stop)

    def sample(self, i, seat, scores, local="OK", other="OK"):
        mid = str(i) * 24
        players = [dict(name="Player", account_id=ACCOUNT, verdicts={local: 1}),
                   dict(name="[author]Demo", player_id=COPY, verdicts={other: 1})]
        if seat:
            players.reverse()
        for j, p in enumerate(players):
            p.update(actions=1, seat=j, score=scores[j], debug="unused")
        data = dict(match_id=mid, players=players, turns=["discard"])
        (self.cache / (mid + ".json")).write_text(json.dumps(data), encoding="utf8")
        return mid

    def populate(self):
        cases = [([2, 0], "OK", "OK"), ([2, 0], "OK", "OK"), ([0, 2], "TLE", "OK"),
                 ([0, 2], "OK", "TLE"), ([1, 1], "OK", "OK")]
        for i, (slot, (scores, local, other)) in enumerate(zip(series.schedule(self.plan), cases), 1):
            mid = self.sample(i, slot["seat"], scores, local, other)
            series.append(self.folder, "pending", seq=i, **slot)
            series.append(self.folder, "created", seq=i, mid=mid, **slot)
            series.append(self.folder, "finished", seq=i, mid=mid, score=scores, **slot)

    def test_series_and_export(self):
        self.populate()
        data = command(*self.args, "--out", self.out)
        self.assertEqual(data["platform"]["total"], dict(games=5, wins=2, losses=2, draws=1, win_rate=0.4))
        self.assertEqual(data["clean"]["total"]["games"], 3)
        self.assertEqual(data["paired_platform"]["total"]["games"], 4)
        self.assertEqual(data["paired_clean"]["total"]["games"], 2)
        self.assertEqual(data["timeouts"]["local"]["losses"], 1)
        self.assertEqual(data["timeouts"]["opponent"]["wins"], 1)
        self.assertFalse(data["timeout_conflicts"])
        self.assertEqual(data["opponents"][0]["version"], 4)
        self.assertEqual(data["anomalies"], {"local:TLE": 1, "opponent:TLE": 1})
        self.assertTrue((self.out / "matches.csv").is_file())
        self.assertIn("我方超时负 1", (self.out / "results.md").read_text(encoding="utf8"))
        self.assertEqual(json.loads((self.out / "summary.json").read_text(encoding="utf8")), data)
        for file in (self.out / "replays").iterdir():
            self.assertNotIn("debug", file.read_text(encoding="utf8"))
        self.assertEqual(data, command(*self.args, "--cache", self.out / "replays"))
        with self.assertRaises(FileExistsError):
            command(*self.args, "--out", self.out)

    def test_missing_or_mismatched_replays_do_not_count(self):
        self.populate()
        self.sample(1, 0, [0, 2])
        self.sample(2, 0, [2, 0])
        path = self.cache / ("3" * 24 + ".json")
        path.write_text(path.read_text().replace(COPY, ACCOUNT))
        (self.cache / ("4" * 24 + ".json")).unlink()
        data = command(*self.args)
        self.assertEqual(len(data["unverified"]), 4)
        self.assertEqual(data["platform"]["total"]["draws"], 1)
        self.assertEqual(data["paired_clean"]["total"]["games"], 0)

    def test_ids_and_missing_rounds(self):
        mid = self.sample(1, 0, [2, 0], local="TLE")
        second = self.sample(2, 1, [0, 2])
        args = ["--offline", "--cache", self.cache, "--ids", mid, second]
        with self.assertRaises(ValueError):
            command(*args)
        with self.assertRaises(ValueError):
            command(*args, mid, "--player", "Player")
        data = command(*args, "--player", "Player")
        self.assertEqual(data["timeout_conflicts"], [1])
        self.assertEqual(data["platform"]["total"]["wins"], 2)
        self.assertEqual(data["paired_platform"]["total"]["games"], 0)

    def test_malformed_opponent_id_cannot_fall_back_to_plan(self):
        slot = next(series.schedule(self.plan))
        mid = "1" * 24
        series.append(self.folder, "pending", seq=1, **slot)
        series.append(self.folder, "created", seq=1, mid=mid, **slot)
        people = [{"name": "Player", "id": ACCOUNT}, {"name": "[author]Demo", "id": "invalid"}]
        log = [{"0": {"verdict": "OK"}}, {"output": {"command": "finish", "content": {"0": 2, "1": 0}}}]
        html = "playerNames = " + json.dumps(people) + "\n_rawLogJSON = " + json.dumps(log)
        with patch.object(report, "page", return_value=html):
            data = command("--series", self.folder)
        self.assertEqual(data["matches"], [])
        self.assertEqual([r["mid"] for r in data["unverified"]], [mid])
        self.assertEqual(data["platform"]["total"]["games"], 0)

    def test_legacy_series_rejects_damaged_logs_and_replaced_plan(self):
        log = self.folder / "events.jsonl"
        original = log.read_bytes()
        log.write_bytes(original.rstrip())
        with self.assertRaisesRegex(ValueError, "不完整"):
            command(*self.args)
        log.write_bytes(original)
        (self.folder / "lineup.json").write_text(json.dumps(dict(self.plan, pairs=1)), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "已变化"):
            command(*self.args)

    def test_public_replay_and_legacy_plan(self):
        mid = "1" * 24
        (self.folder / "lineup.json").write_text(json.dumps({"opponents": [BOT]}))
        series.append(self.folder, "created", mid=mid, rank=1, seq=1, seat=0)
        people = [{"name": "Player", "imgid": "/avatar/" + ACCOUNT + ".png"}, {"name": "[author]Demo"}]
        log = [{"0": {"verdict": "OK"}}, {"output": {"command": "finish", "content": {"0": 2, "1": 0}}}]
        html = "playerNames = " + json.dumps(people) + "\n_rawLogJSON = " + json.dumps(log)
        with patch.object(report, "page", return_value=html):
            data = command("--series", self.folder, "--game", "Amazons", "--player", "Player")
        self.assertEqual(data["matches"][0]["version_source"], "plan")
        self.assertEqual(data["matches"][0]["result"], "win")
