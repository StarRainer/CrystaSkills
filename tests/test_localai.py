"""Offline local AI protocol, series lifecycle, and CLI checks."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/botzone/scripts"))
import localai as cli
from _botzone import localai as api, localai_auth, series

ACCOUNT, GAME, BOT, COPY, MID = [char * 24 for char in "abcde"]
SAMPLE = {"game": "Amazons", "game_id": GAME}
ENTRY = dict(rank=1, name="Example", author="author", version=3, bot_id=BOT, copy_id=COPY)
FIRST = api.FIRST
MOVE = "2 0 3 1 2 0"
WHITE = "2 7 3 6 2 7"


def command(*args):
    with patch.object(sys, "argv", ["localai.py", *map(str, args)]):
        return cli.main()


class ProtocolTests(unittest.TestCase):
    def test_poll_multiple_games_and_aborts(self):
        other = "f" * 24
        raw = f"1 2\n{MID}\n{FIRST}\n{COPY} 1 2 2 0\n{other} 0 0"
        moves, scores = api.parse_poll(raw)
        self.assertEqual(moves[MID], FIRST)
        self.assertEqual(scores[COPY], (1, [2, 0]))
        self.assertEqual(scores[other], (0, []))
        for bad in ("", "0 1", "0 0\nsurprise", "1 0\nbad\nmove", f"0 1\n{MID} 0 2 1 nan"):
            with self.assertRaises(ValueError):
                api.parse_poll(bad)

    def test_fixed_origin_scope_and_seats(self):
        cl = api.Client(ACCOUNT, "mock")
        with patch.object(cl, "_request", return_value=(200, MID, None)) as request:
            for seat in (0, 1):
                self.assertEqual(cl.create("Amazons", seat, COPY), MID)
                headers = request.call_args.args[1]
                self.assertEqual(headers[f"X-Player-{seat}"], "me")
                self.assertEqual(headers[f"X-Player-{1-seat}"], COPY)
                self.assertEqual(headers["X-Game"], "Amazons")
            with self.assertRaises(ValueError):
                cl.create("Amazons\nX-Initdata: bad", 0, COPY)
            request.return_value = (200, f"1 0\n{COPY}\n{FIRST}", None)
            self.assertEqual(cl.poll(MID, MOVE), (None, None))
            self.assertEqual(request.call_args.args[1], {"X-Match-" + MID: MOVE})
        with patch.object(api, "HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 302
            response.read.return_value = b"moved"
            response.getheader.return_value = None
            with self.assertRaises(api.TransportError):
                cl.create("Amazons", 0, COPY)
            self.assertEqual(connection.call_count, 1)
            self.assertEqual(connection.call_args.args[0], "www.botzone.org.cn")

    def test_cooldown_and_secret_redaction(self):
        marker = "mockOnly"
        cl = api.Client(ACCOUNT, marker)
        with patch.object(cl, "_request", return_value=(403, "please wait for another 120 seconds.", "150")):
            with self.assertRaises(api.Cooldown) as err:
                cl.create("Amazons", 0, COPY)
            self.assertEqual(err.exception.args, (150,))
        with patch.object(api, "HTTPSConnection", side_effect=OSError(marker)):
            with self.assertRaises(api.TransportError) as err:
                cl.poll(MID)
            self.assertNotIn(marker, str(err.exception))
        with patch.dict(os.environ, {"BOTZONE_LOCALAI_KEY": marker, "BOTZONE_COOKIE": marker}):
            with patch.object(subprocess, "run", return_value=Mock(stdout=MOVE.encode())) as proc:
                self.assertEqual(api.decide("bot", [], FIRST, "amazons", 1500), MOVE)
                self.assertFalse(any(k.startswith("BOTZONE_") for k in proc.call_args.kwargs["env"]))
            self.assertEqual(localai_auth.credential(ACCOUNT), marker)
            self.assertNotIn("BOTZONE_LOCALAI_KEY", os.environ)

    def test_refused_access_is_distinct_from_transport_and_cooldown(self):
        client = api.Client(ACCOUNT, "mockOnly")
        for code in (401, 403):
            with patch.object(client, "_request", return_value=(code, "mockOnly", None)):
                for call in (lambda: client.create("Amazons", 0, COPY), lambda: client.poll(MID)):
                    with self.assertRaisesRegex(PermissionError, "密钥") as denied:
                        call()
                    self.assertNotIn("mockOnly", str(denied.exception))

    def test_adapters(self):
        self.assertEqual(api.engine_input([(FIRST, MOVE)], WHITE, "amazons"), f"2\n{FIRST}\n{MOVE}\n{WHITE}\n")
        self.assertEqual(api.normalize('{"request":{"x0":2,"y0":7,"x1":3,"y1":6,"x2":2,"y2":7}}', "amazons"), WHITE)
        self.assertEqual(api.engine_input([], "abc", "simple"), "1\nabc\n")
        self.assertEqual(json.loads(api.engine_input([("1", "2")], "3", "json")),
                         {"requests": [1, 3], "responses": [2]})
        with patch.object(subprocess, "run", return_value=Mock(stdout=b"1\nX-Game: other\n")):
            with self.assertRaises(ValueError):
                api.decide("bot", [], FIRST, "simple", 500)


class SeriesTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "run"
        self.exe = Path(sys.executable)
        self.args = ["run", "--game", "Amazons", "--engine", self.exe, "--out", self.out, "--account", ACCOUNT]
        self.resume = ["resume", self.out, "--engine", self.exe, "--account", ACCOUNT]
        block = patch("http.client.HTTPSConnection.connect", side_effect=AssertionError("no network"))
        block.start()
        self.addCleanup(block.stop)
        env = patch.dict(os.environ, {"BOTZONE_LOCALAI_KEY": "mockOnly", "BOTZONE_USER_ID": ACCOUNT})
        env.start()
        self.addCleanup(env.stop)

    def preview(self, entries=(ENTRY,), pairs=1):
        with patch.object(series, "query", return_value={**SAMPLE, "bots": entries}), \
                patch.object(cli, "credential", side_effect=AssertionError("preview requested credentials")):
            return command(*self.args, "--top", len(entries), "--pairs", pairs, "--dry-run")

    def test_missing_key_never_starts_a_match_or_consumes_a_pause(self):
        with patch.object(cli, "credential", side_effect=ValueError("LOCALAI_KEY_REQUIRED")) as key, \
                patch.object(cli, "Client") as remote, \
                patch.object(series, "query", return_value={**SAMPLE, "bots": [ENTRY]}):
            with self.assertRaisesRegex(ValueError, "LOCALAI_KEY_REQUIRED"):
                command(*self.args, "--top", 1)
            self.assertFalse(self.out.exists())
            self.preview()
            command("stop", self.out)
            with self.assertRaisesRegex(ValueError, "LOCALAI_KEY_REQUIRED"):
                command(*self.resume)
            self.assertTrue(command("status", self.out)["stop_requested"])
            self.assertEqual([c.args for c in key.call_args_list], [(ACCOUNT,), (ACCOUNT,)])
            remote.assert_not_called()

    def test_two_complete_pairs_per_opponent(self):
        result = self.preview([ENTRY, dict(ENTRY, rank=2, bot_id="1"*24, copy_id="2"*24)], 2)
        self.assertEqual(result["planned"], 8)
        self.assertEqual([(s["opponent"], s["seat"]) for s in series.schedule(result["plan"])],
                         [(0, 0), (0, 1), (1, 0), (1, 1)] * 2)

    def test_version_by_id_and_name(self):
        item = {"game_id": GAME, "author": "author", "name": "Example",
                "versions": [{"version": 3, "version_id": COPY, "disabled": False}]}
        with patch.object(series, "query", return_value={"bots": [ENTRY]}), \
                patch.object(series, "page", return_value="{}"), patch.object(series, "parse_versions", return_value=item):
            for target in (BOT, "Example"):
                self.assertEqual(series.opponent(SAMPLE, target, "3")["copy_id"], COPY)
            item["versions"][0]["disabled"] = True
            with self.assertRaises(ValueError):
                series.opponent(SAMPLE, BOT, COPY)

    def test_pause_resume_and_replay_fallback(self):
        self.preview()
        remote = Mock()

        def finish_after_stop(mid, reply):
            if not reply:
                return FIRST, None
            self.assertEqual(reply, MOVE)
            command("stop", self.out)
            raise api.TransportError()

        remote.create.return_value = MID
        remote.poll.side_effect = finish_after_stop
        with patch.object(cli, "Client", return_value=remote), patch.object(series, "decide", return_value=MOVE), \
                patch.object(series, "recover_score", return_value=(0, [2, 0])):
            self.assertEqual(command(*self.resume)["finished"], 1)
        remote.create.assert_called_once_with("Amazons", 0, COPY)
        self.assertTrue(command("status", self.out)["stop_requested"])
        remote.poll.side_effect = [(MOVE, None), (None, (1, [0, 2]))]
        remote.create.return_value = "1"*24
        with patch.dict(os.environ, {"BOTZONE_LOCALAI_KEY": "mockOnly"}), \
                patch.object(cli, "Client", return_value=remote), patch.object(series, "decide", return_value=WHITE):
            self.assertEqual(command(*self.resume)["finished"], 2)
            self.assertEqual(command(*self.resume)["finished"], 2)
        remote.create.assert_called_with("Amazons", 1, COPY)
        self.assertEqual(remote.create.call_count, 2)
        for path in self.out.iterdir():
            self.assertNotIn(b"mockOnly", path.read_bytes())

    def test_lost_create_reply_and_reconciliation(self):
        self.preview()
        remote = Mock()
        remote.create.side_effect = api.TransportError("mockOnly")
        with patch.object(cli, "Client", return_value=remote):
            for _ in range(2):
                with self.assertRaises(ValueError) as error:
                    command(*self.resume)
                self.assertNotIn("mockOnly", str(error.exception))
        remote.create.assert_called_once()
        self.assertTrue(command("status", self.out)["uncertain"])
        players = [{"id": ACCOUNT}, {"name": "[author]Example", "id": COPY}]
        with patch.object(cli, "page", return_value="playerNames = " + json.dumps(players)):
            self.assertEqual(command("resolve", self.out, "--match-id", MID)["active"], MID)
        with self.assertRaises(ValueError):
            command("resolve", self.out, "--not-created")

    def test_duplicate_requests_and_restart(self):
        self.preview()
        remote = Mock()
        remote.create.return_value = MID
        remote.poll.side_effect = [(FIRST, None), (FIRST, None), KeyboardInterrupt]
        with patch.object(cli, "Client", return_value=remote), patch.object(series, "decide", return_value=MOVE) as ai:
            with self.assertRaises(KeyboardInterrupt):
                command(*self.resume)
            ai.assert_called_once()
        self.assertEqual(len(series.restore(self.out).history), 1)
        command("stop", self.out)
        current = series.restore(self.out)
        with patch.object(series, "recover_score", return_value=(0, [2, 0])):
            self.assertEqual(series.Series(self.out, self.exe, remote, current).run()["finished"], 1)
        self.assertEqual(remote.create.call_count, 1)

    def test_second_stop_during_auth_preserves_the_new_pause(self):
        self.preview()
        command("stop", self.out)

        def request_stop(account):
            self.assertEqual(account, ACCOUNT)
            command("stop", self.out)
            return "mockOnly"

        with patch.object(cli, "credential", side_effect=request_stop), patch.object(cli, "Client") as client:
            self.assertEqual(command(*self.resume)["finished"], 0)
            client.return_value.create.assert_not_called()
        self.assertTrue(command("status", self.out)["stop_requested"])

    def test_manifest_tampering_and_exclusive_run(self):
        self.preview()
        with series.exclusive(self.out):
            with self.assertRaises(ValueError):
                command(*self.resume)
        plan = self.out / "lineup.json"
        plan.write_bytes(plan.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            command(*self.resume)

    def test_stop_during_auth_and_engine_verification(self):
        self.preview()
        remote = Mock()

        def stop(account):
            self.assertEqual(account, ACCOUNT)
            command("stop", self.out)
            return "mockOnly"

        with patch.object(cli, "Client", return_value=remote), patch.object(cli, "credential", side_effect=stop):
            self.assertEqual(command(*self.resume)["finished"], 0)
        digest = series.fingerprint(self.exe)

        def interrupt(_):
            stop(ACCOUNT)
            return digest

        with patch.object(cli, "Client", return_value=remote), patch.object(series, "fingerprint", side_effect=interrupt):
            self.assertEqual(command(*self.resume)["finished"], 0)
        remote.create.assert_not_called()

    def test_damaged_log_and_duplicate_id(self):
        self.preview()
        log = self.out / "events.jsonl"
        data = log.read_bytes()
        log.write_bytes(data.rstrip(b"\r\n"))
        with self.assertRaises(ValueError):
            command(*self.resume)
        log.write_bytes(data)
        remote = Mock()
        remote.create.return_value = MID
        remote.poll.return_value = (None, (0, [2, 0]))
        with patch.object(cli, "Client", return_value=remote), self.assertRaises(ValueError):
            command(*self.resume)
        state = series.restore(self.out)
        self.assertEqual(state.done, 1)
        self.assertTrue(state.pending)
        self.assertEqual(state.ids, {MID})

    def test_manual_identity_and_version(self):
        plan = self.preview()["plan"]
        slot = next(series.schedule(plan))
        series.append(self.out, "pending", seq=1, **slot)
        people = [{"id": BOT, "imgid": "/avatar/" + ACCOUNT + ".png"}, {"name": "[author]Example"}]
        args = ["resolve", self.out, "--match-id", MID]
        with patch.object(cli, "page", side_effect=lambda url: "playerNames = " + json.dumps(people)):
            with self.assertRaises(ValueError):
                command(*args, "--confirm-version")
            people[0].pop("id")
            with self.assertRaises(ValueError):
                command(*args)
            self.assertEqual(command(*args, "--confirm-version")["active"], MID)

    def test_repeats_capped(self):
        self.preview()
        remote = Mock()
        remote.create.return_value = MID
        remote.poll.return_value = (FIRST, None)
        with patch.object(cli, "Client", return_value=remote), patch.object(series, "decide", return_value=MOVE), \
                patch.object(series.time, "sleep"), self.assertRaises(ValueError):
            command(*self.resume)
        self.assertEqual(remote.poll.call_count, 5)
        self.assertEqual(command("status", self.out)["active"], MID)
        self.assertEqual(len(series.restore(self.out).history), 1)

    def test_full_series_cooldown_and_no_replay_on_resume(self):
        self.preview([ENTRY, dict(ENTRY, rank=2, bot_id="1"*24, copy_id="2"*24)], 2)
        remote = Mock()
        remote.create.side_effect = [api.Cooldown(2)] + [str(i)*24 for i in range(8)]
        remote.poll.side_effect = [(None, (i % 2, [2, 0])) for i in range(8)]
        with patch.object(cli, "Client", return_value=remote), patch.object(series.time, "sleep") as sleep, \
                patch.object(series.time, "time", side_effect=range(100, 200)):
            self.assertEqual(command(*self.resume)["finished"], 8)
            self.assertEqual(command(*self.resume)["remaining"], 0)
        sleep.assert_called()
        self.assertEqual(remote.create.call_count, 9)
        self.assertEqual(len(series.restore(self.out).ids), 8)

    def test_reconnect_after_send_reuses_move_and_tracks_delay(self):
        self.preview()
        remote = Mock()
        remote.create.return_value = MID
        remote.poll.side_effect = [(FIRST, None), api.TransportError(), (FIRST, None), (None, (0, [2, 0]))]
        with patch.object(cli, "Client", return_value=remote), patch.object(series, "decide", return_value=MOVE) as ai, \
                patch.object(series.time, "sleep", side_effect=lambda _: command("stop", self.out)), \
                patch.object(series, "page", return_value="") as lookup:
            self.assertEqual(command(*self.resume)["finished"], 1)
        ai.assert_called_once()
        lookup.assert_called_once_with("/match/" + MID, timeout=2)
        self.assertEqual([c.args[1] for c in remote.poll.call_args_list], [None, MOVE, None, MOVE])
        events = (self.out / "events.jsonl").read_text(encoding="utf8").splitlines()
        retries = [json.loads(line)["reason"] for line in events if '"poll_retry"' in line]
        self.assertEqual(retries, ["connection", "repeated_move"])
        self.assertEqual(series.restore(self.out).done, 1)
