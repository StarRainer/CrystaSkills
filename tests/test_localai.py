"""Offline local AI protocol, single-match relay, and CLI checks."""

import asyncio
import io
import json
from http.client import HTTPResponse
import os
from contextlib import redirect_stderr
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/botzone/scripts"))
import localai as cli
from _botzone import RateLimited, catalog, run, session
from _botzone.errors import Problem
from _botzone.localai import auth as localai_auth, client as api, play

ACCOUNT, GAME, BOT, COPY, MID = [char * 24 for char in "abcde"]
SAMPLE = dict(game="Amazons", game_id=GAME, min_players=2, max_players=2)
LIVE = dict(game_id=GAME, version=3, version_id=COPY, disabled=False)
FIRST = "-1 -1 -1 -1 -1 -1"
MOVE = "2 0 3 1 2 0"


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
            players = [BOT, "me", COPY, COPY]
            self.assertEqual(cl.create("Four", players), MID)
            request.assert_called_once_with("runmatch", {
                "X-Game": "Four", "X-Player-0": BOT, "X-Player-1": "me",
                "X-Player-2": COPY, "X-Player-3": COPY})
            for invalid in ([], ["me"], [BOT, COPY], ["me", "me"], ["me", "bad"]):
                with self.assertRaises(ValueError):
                    cl.create("Four", invalid)
            with self.assertRaises(ValueError):
                cl.create("Amazons\nX-Initdata: bad", ["me", COPY])
            request.return_value = (200, f"1 0\n{COPY}\n{FIRST}", None)
            self.assertEqual(cl.poll(MID, MOVE), (None, None))
            self.assertEqual(request.call_args.args[1], {"X-Match-" + MID: MOVE})
        with patch.object(api, "HTTPSConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 302
            response.read.return_value = b"moved"
            response.getheader.return_value = None
            with self.assertRaises(api.TransportError):
                cl.create("Amazons", ["me", COPY])
            self.assertEqual(connection.call_count, 1)
            self.assertEqual(connection.call_args.args[0], "www.botzone.org.cn")

    def test_cooldown_and_secret_redaction(self):
        marker = "mockOnly"
        cl = api.Client(ACCOUNT, marker)
        with patch.object(cl, "_request", return_value=(403, "please wait for another 120 seconds.", 150)):
            with self.assertRaises(RateLimited) as err:
                cl.create("Amazons", ["me", COPY])
            self.assertEqual(err.exception.details["retry_after"], 150)
            self.assertEqual(err.exception.details["http_status"], 403)
        with patch.object(cl, "_request", return_value=(429, marker, 25)) as request:
            with self.assertRaises(RateLimited) as paused:
                cl.poll(MID, MOVE)
            self.assertEqual(paused.exception.details["match_id"], MID)
            self.assertEqual(paused.exception.details["retry_after"], 25)
            self.assertNotIn(marker, str(paused.exception))
            request.assert_called_once()
        with patch.object(api, "HTTPSConnection", side_effect=OSError(marker)):
            with self.assertRaises(api.TransportError) as err:
                cl.poll(MID)
            self.assertNotIn(marker, str(err.exception))

    def test_only_connection_setup_failures_are_safe_to_retry(self):
        for stage in ("connect", "request", "getresponse", "read"):
            with self.subTest(stage=stage), patch.object(api, "HTTPSConnection") as connection:
                conn = connection.return_value
                if stage == "connect":
                    conn.sock = None
                method = conn.getresponse.return_value.read if stage == "read" else getattr(conn, stage)
                method.side_effect = TimeoutError("mockOnly")
                client = api.Client(ACCOUNT, "mockOnly")
                with self.assertRaises(api.TransportError) as error:
                    client.poll(MID, MOVE)
                self.assertEqual(isinstance(error.exception, api.RequestNotSent), stage == "connect")
                self.assertEqual(conn.request.called, stage != "connect")
                self.assertNotIn("mockOnly", str(error.exception))
                conn.close.assert_called_once()

    def test_refused_access_is_distinct_from_transport_and_cooldown(self):
        client = api.Client(ACCOUNT, "mockOnly")
        for code in (401, 403):
            with patch.object(client, "_request", return_value=(code, "mockOnly", None)):
                for call in (lambda: client.create("Amazons", ["me", COPY]), lambda: client.poll(MID)):
                    with self.assertRaisesRegex(Problem, "key") as denied:
                        call()
                    self.assertNotIn("mockOnly", str(denied.exception))
                    with redirect_stderr(io.StringIO()) as output:
                        self.assertEqual(run(call), 1)
                    info = json.loads(output.getvalue())
                    self.assertEqual(info["error_code"], "LOCALAI_ACCESS_DENIED")
                    self.assertEqual(info["http_status"], code)
                    self.assertNotIn("mockOnly", output.getvalue())

    def test_known_refusal_or_pause_survives_a_broken_response_body(self):
        for code, delay, expected in (
                (429, 150, "RATE_LIMITED"), (403, 60, "RATE_LIMITED"), (403, None, "LOCALAI_ACCESS_DENIED"),
                (401, None, "LOCALAI_ACCESS_DENIED"), (503, 90, "HTTP_ERROR"), (429, 0, "RATE_LIMITED"),
                (400, None, "REJECTED")):
            for phase in ("create", "poll"):
                with self.subTest(code=code, phase=phase), patch.object(api, "HTTPSConnection") as conn:
                    socket = Mock()
                    wait = f"Retry-After: {delay}\r\n" if delay is not None else ""
                    head = f"HTTP/1.1 {code} Error\r\n{wait}Content-Length: 8\r\n\r\n".encode()
                    socket.makefile.return_value = io.BytesIO(head + b"error")
                    response = HTTPResponse(socket)
                    response.begin()
                    conn.return_value.getresponse.return_value = response
                    client = api.Client(ACCOUNT, "mockOnly")
                    with self.assertRaises(Problem) as err, patch("asyncio.sleep"):
                        if phase == "create":
                            client.create("Amazons", ["me", COPY])
                        else:
                            asyncio.run(play._next_event(client, MID, FIRST, MOVE))
                    details = err.exception.details
                    self.assertEqual(details["error_code"], "WRITE_UNKNOWN" if code == 503 and phase == "create"
                                     else expected)
                    self.assertEqual(details.get("retry_after"), delay)
                    self.assertEqual(details["http_status"], code)
                    self.assertEqual(details["phase"], phase)
                    if phase == "poll":
                        self.assertEqual(details["match_id"], MID)
                    conn.return_value.request.assert_called_once()

    def test_partial_http_results_never_finish_a_game_or_start_another(self):
        full = f"0 1\n{MID} 0 2 2 10".encode()
        for action, status, payload, declared in (
                ("poll", 200, full[:-1], len(full)), ("poll", 206, full, len(full)),
                ("create", 200, MID.encode(), len(MID) + 1), ("poll", 200, full, len(full))):
            with self.subTest(action=action, status=status, size=len(payload)):
                socket = Mock()
                headers = f"HTTP/1.1 {status} OK\r\nContent-Length: {declared}\r\n\r\n".encode()
                socket.makefile.return_value = io.BytesIO(headers + payload)
                response = HTTPResponse(socket)
                response.begin()
                client = api.Client(ACCOUNT, "mockOnly")
                conn = client._conn = Mock()
                conn.getresponse.return_value = response
                with patch.object(api, "HTTPSConnection", return_value=conn):
                    if status == 200 and declared == len(payload):
                        self.assertEqual(client.poll(MID), (None, (0, [2, 10])))
                    else:
                        with self.assertRaises(api.TransportError):
                            if action == "create":
                                client.create("Amazons", ["me", COPY])
                            else:
                                client.poll(MID, MOVE)
                        self.assertIsNone(client._conn)
                conn.request.assert_called_once()

    def test_file_permission_errors_stay_local(self):
        with redirect_stderr(io.StringIO()) as output:
            self.assertEqual(run(Mock(side_effect=PermissionError("private"))), 1)
        self.assertEqual(json.loads(output.getvalue())["error_code"], "LOCAL_IO")
        self.assertNotIn("private", output.getvalue())


class CommandTests(unittest.TestCase):
    def test_player_list_is_last(self):
        with patch.object(cli, "play") as runner:
            for players in (["me", BOT], [BOT, "me", COPY], [BOT, COPY, MID, "me"]):
                command("play", "Demo", "my engine", "simple", *players)
                runner.assert_called_with("Demo", Path("my engine"), "simple", players)

    def test_invalid_command_cannot_start(self):
        with patch.object(cli, "play") as runner, redirect_stderr(io.StringIO()):
            for tail in ([], ["me", BOT], ["simple", "me"], ["simple", BOT, COPY],
                         ["json", "me", "me"], ["simple", "me", "bad"], ["me", BOT, "simple"]):
                with self.assertRaises(SystemExit):
                    command("play", "Demo", "engine", *tail)
            for removed in ("run", "status", "resume", "stop", "resolve"):
                with self.assertRaises(SystemExit):
                    command(removed)
            runner.assert_not_called()

    def test_platform_counts_from_named_cell(self):
        for cell, bounds in [("2 - 4", (2, 4)), ("3", (3, 3)), ("unknown", (None, None))]:
            row = catalog.Row(game_id=GAME, props=["name", "numberOfPlayers"], cells=["Demo", cell])
            game = catalog.games([row])[0]
            self.assertEqual((game.get("min_players"), game.get("max_players")), bounds)
            if bounds[0] is None:
                with self.assertRaisesRegex(ValueError, "player count"):
                    play.lineup(game, ["me", BOT])

    def test_account_selection(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(session, "Session") as login, \
                patch.object(localai_auth, "CAN_SAVE", False), \
                patch.object(localai_auth, "_has_session", return_value=True) as has_session, \
                patch.object(localai_auth, "status") as status, \
                patch.object(localai_auth, "credential", return_value="mock"):
            login.return_value.identity.return_value = dict(account_id=BOT)
            self.assertEqual(localai_auth.play_credentials()[0]["account_id"], BOT)
            login.return_value.identity.side_effect = session.AuthRequired()
            with self.assertRaises(session.AuthRequired):
                localai_auth.play_credentials()
            has_session.return_value = False
            status.return_value = dict(external=False, saved_accounts=[ACCOUNT])
            self.assertEqual(localai_auth.play_credentials()[0]["account_id"], ACCOUNT)
            for external, accounts in ((False, []), (False, [ACCOUNT, BOT]), (True, [ACCOUNT])):
                status.return_value = dict(external=external, saved_accounts=accounts)
                with self.assertRaisesRegex(ValueError, "BOTZONE_USER_ID"):
                    localai_auth.play_credentials()
            os.environ["BOTZONE_USER_ID"] = ACCOUNT
            self.assertEqual(localai_auth.play_credentials()[0]["account_id"], ACCOUNT)
            os.environ["BOTZONE_USER_ID"] = "invalid"
            with self.assertRaises(ValueError):
                localai_auth.play_credentials()


class MatchTests(unittest.TestCase):
    def setUp(self):
        for name in ("Client", "public_bot", "select_game", "play_credentials"):
            stub = patch.object(play, name)
            setattr(self, name, stub.start())
            self.addCleanup(stub.stop)
        self.select_game.return_value = SAMPLE
        self.public_bot.return_value = LIVE
        self.identity = dict(account_id=ACCOUNT, login_account=ACCOUNT, key_source="saved")
        self.play_credentials.return_value = (self.identity, "mock")
        self.client = self.Client.return_value
        self.client.create.return_value = MID
        self.stderr = io.StringIO()
        capture = redirect_stderr(self.stderr)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def match(self, *players):
        return command("play", "Demo", sys.executable, "simple", *players)

    def test_reject_before_auth_or_creation(self):
        with self.assertRaisesRegex(ValueError, "2 players"):
            self.match(BOT, "me", COPY)
        self.public_bot.assert_not_called()
        for changes in [dict(disabled=True), dict(disabled=None), dict(game_id=MID)]:
            self.public_bot.return_value = {**LIVE, **changes}
            with self.assertRaisesRegex(ValueError, "seat 1"):
                self.match("me", BOT)
        with self.assertRaises((ValueError, OSError)):
            command("play", "Demo", Path(sys.executable).parent, "simple", "me", BOT)
        self.play_credentials.assert_not_called()
        self.Client.assert_not_called()

    def test_missing_credentials_never_create(self):
        self.play_credentials.side_effect = ValueError("LOCALAI_KEY_REQUIRED")
        with self.assertRaisesRegex(ValueError, "LOCALAI_KEY_REQUIRED"):
            self.match(BOT, "me")
        self.Client.assert_not_called()

    def test_four_seats_and_tied_rank(self):
        self.select_game.return_value = dict(SAMPLE, game="Four", min_players=3, max_players=4)
        self.public_bot.side_effect = [LIVE, dict(LIVE, version_id=GAME)]
        self.client.poll.return_value = (None, (2, [10, -2, 5, 5]))
        summary = self.match(BOT, ACCOUNT, "me", BOT)
        self.client.create.assert_called_once_with("Four", [COPY, GAME, "me", COPY])
        self.assertEqual(self.public_bot.call_count, 2)
        self.assertEqual([p["player"] for p in summary["players"]], [BOT, ACCOUNT, "me", BOT])
        self.assertEqual((summary["seat"], summary["rank"], summary["result"]), (2, 2, "finished"))
        self.assertEqual(summary["scores"], [10, -2, 5, 5])
        self.Client.assert_called_once_with(ACCOUNT, "mock")
        self.assertEqual({k: summary[k] for k in self.identity}, self.identity)
        self.assertIn(ACCOUNT, self.stderr.getvalue())
        self.assertIn(MID, self.stderr.getvalue())
        self.assertNotIn("mock", self.stderr.getvalue())
        self.client.close.assert_called_once()

    def test_three_player_identical_requests_after_success_are_distinct(self):
        self.select_game.return_value = dict(SAMPLE, game="Three", min_players=3, max_players=3)
        # The second send succeeded. A later read-only poll timed out.
        self.client.poll.side_effect = [("again", None), ("again", None), (None, None),
                                        api.TransportError(), ("again", None), (None, (1, [1, 2, 0]))]
        with patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            engine.return_value.persistent = False
            engine.return_value.decide.side_effect = ["move1", "move2", "move3"]
            summary = self.match(BOT, "me", BOT)
            engine.return_value.close.assert_awaited_once()
        self.assertEqual(summary["turns"], 3)
        self.assertEqual(summary["rank"], 1)
        self.assertEqual([c.args[1] for c in self.client.poll.call_args_list],
                         [None, "move1", "move2", None, None, "move3"])
        self.client.create.assert_called_once()

    def test_unsent_reply_is_reused_until_the_first_possible_send(self):
        self.client.poll.side_effect = [(FIRST, None), api.RequestNotSent(), api.RequestNotSent(),
                                        api.TransportError(), (FIRST, None), (None, (0, [2, 0]))]
        with patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            engine.return_value.persistent = False
            engine.return_value.decide.return_value = MOVE
            summary = self.match("me", BOT)
            engine.return_value.decide.assert_awaited_once_with(FIRST)
        self.assertEqual([c.args[1] for c in self.client.poll.call_args_list],
                         [None, MOVE, MOVE, MOVE, None, None])
        self.assertEqual((summary["turns"], summary["result"]), (1, "win"))
        self.client.create.assert_called_once()

    def test_server_error_switches_to_read_only_polls_after_connect_retry(self):
        real_client = api.Client(ACCOUNT, "mockOnly")
        self.Client.return_value = real_client
        other = "f" * 24
        events = [
            (200, MID, None),
            (200, f"1 0\n{MID}\n{FIRST}", None),
            api.RequestNotSent(),
            (503, "", None),
            (200, f"1 0\n{other}\nother request", None),
            (200, f"1 0\n{MID}\n{FIRST}", None),
            (200, f"0 1\n{MID} 0 2 2 0", None),
        ]
        with patch.object(real_client, "_request", side_effect=events) as network, \
                patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            player = engine.return_value
            player.persistent = False
            player.decide.return_value = MOVE
            result = self.match("me", BOT)
            player.decide.assert_awaited_once_with(FIRST)
        self.assertEqual(result["turns"], 1)
        headers = {"X-Match-" + MID: MOVE}
        self.assertEqual([c.args[1] for c in network.call_args_list if c.args[0] == "localai"],
                         [{}, headers, headers, {}, {}, {}])

    def test_unsent_attempts_have_a_limit_and_never_recreate(self):
        self.client.poll.side_effect = [(FIRST, None)] + [api.RequestNotSent()] * 6
        with patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            player = engine.return_value
            player.persistent = False
            player.decide.return_value = MOVE
            with self.assertRaisesRegex(ValueError, "not sent"):
                self.match("me", BOT)
            player.decide.assert_awaited_once_with(FIRST)
            player.close.assert_awaited_once()
        self.assertEqual(self.client.poll.call_count, 7)
        self.client.create.assert_called_once()

    def test_uncertain_json_reply_survives_idle_polls_until_new_request(self):
        original = '{"hand":[4,5],"bid":0}'
        repeated = '{ "bid": 0, "hand": [4, 5] }'
        later = '{"hand":[4,5],"bid":1}'
        self.client.poll.side_effect = [(original, None), api.TransportError(), (None, None),
                                        api.TransportError(), (repeated, None), (later, None),
                                        (later, None), (None, (0, [1, 1]))]
        with patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            player = engine.return_value
            player.persistent = True
            player.decide.side_effect = ["a", "b", "c"]
            summary = command("play", "Demo", sys.executable, "json", "me", BOT)
            self.assertEqual([c.args[0] for c in player.decide.await_args_list], [original, later, later])
        self.assertEqual([c.args[1] for c in self.client.poll.call_args_list],
                         [None, "a", None, None, None, None, "b", "c"])
        self.assertEqual(summary["turns"], 3)

    def test_uncertain_repeats_stop_with_match_link_and_no_resubmission(self):
        self.client.poll.side_effect = [(FIRST, None), api.TransportError()] + [(FIRST, None)] * 5
        with patch.object(play, "Engine", autospec=True) as engine, patch("asyncio.sleep"):
            player = engine.return_value
            player.persistent = True
            player.decide.return_value = MOVE
            with self.assertRaisesRegex(ValueError, "confirm move delivery") as error:
                self.match("me", BOT)
            player.decide.assert_awaited_once_with(FIRST)
            player.close.assert_awaited_once()
        self.assertIn(MID, str(error.exception))
        self.assertIn("/match/" + MID, self.stderr.getvalue())
        self.assertEqual([c.args[1] for c in self.client.poll.call_args_list],
                         [None, MOVE, None, None, None, None, None])
        self.client.create.assert_called_once()
        self.client.close.assert_called_once()

    def test_terminal_results(self):
        for scores, expected in [([1, 0], "loss"), ([0, 1], "win"), ([1, 1], "draw"), ([], "aborted")]:
            self.assertEqual(play.result(1, 2, (1, scores))["result"], expected)
        for final in [(1, [1, 2]), (0, [3, 1, 0])]:
            with self.assertRaisesRegex(ValueError, "seat"):
                play.result(0, 2, final)

    def test_never_recreate_after_unknown_creation_or_cooldown(self):
        self.client.create.side_effect = [api.RequestNotSent(), api.TransportError(), RateLimited(after=42)]
        for message in ("not sent", "unconfirmed", "42"):
            with self.assertRaisesRegex(ValueError, message):
                self.match(BOT, "me")
        self.assertEqual(self.client.create.call_count, 3)
        self.client.poll.assert_not_called()

    def test_poll_timeout_and_ctrl_c_release_client(self):
        self.client.poll.side_effect = api.TransportError()
        with patch("asyncio.sleep"), self.assertRaisesRegex(ValueError, "Check the result"):
            self.match("me", BOT)
        self.client.create.assert_called_once()
        self.assertEqual(self.client.poll.call_count, 6)
        self.client.poll.side_effect = KeyboardInterrupt()
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.match("me", BOT)
        self.assertEqual(self.client.close.call_count, 2)
