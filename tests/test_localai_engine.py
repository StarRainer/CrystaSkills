"""Exercise real child processes without a Botzone account or a game project."""

import asyncio
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/botzone/scripts"))
import localai
from _botzone import session
from _botzone.localai import auth, client, engine, play
from _botzone.localai.protocol import Conversation

FIRST = "-1 -1 -1 -1 -1 -1"
MOVE = "2 0 3 1 2 0"
WHITE = "2 7 3 6 2 7"
START = asyncio.create_subprocess_exec


class ProtocolTests(unittest.TestCase):
    def test_json_coordinate_adapter_both_directions(self):
        for game, text, obj in [
            ("Amazons", WHITE, dict(x0=2, y0=7, x1=3, y1=6, x2=2, y2=7)),
            ("Ataxx", "0 0 1 0", dict(x0=0, y0=0, x1=1, y1=0)),
        ]:
            chat = Conversation(game, "simple")
            self.assertEqual(chat.receive(json.dumps({"request": obj}), False), f"1\n{text}\n\n\n")
            self.assertEqual(json.loads(chat.reply([text], False)), obj)
            chat = Conversation(game, "json")
            self.assertEqual(json.loads(chat.receive(text, False)), {"requests": [obj], "responses": []})
            self.assertEqual(chat.reply([json.dumps({"response": obj})], False), text)

    def test_string_requests_and_debug_not_forwarded(self):
        chat = Conversation("Cards", "json")
        self.assertEqual(json.loads(chat.receive("3 2 DRAW", False))["requests"], ["3 2 DRAW"])
        self.assertEqual(chat.reply(['{"response":"PASS","debug":"local"}'], False), "PASS")
        chat = Conversation("Other", "simple")
        chat.receive("game", False)
        self.assertEqual(chat.reply(["first", "debug", "data", "extra"], False), "first")
        self.assertEqual(chat.receive("next", False), "2\ngame\nfirst\nnext\ndata\nextra\n")

    def test_malformed_replies(self):
        chat = Conversation("Amazons", "json")
        chat.receive(FIRST, False)
        for bad in [[], ["{}"], ["{bad"], ["{}", "{}"], ['{"response":{"x0":1}}']]:
            with self.assertRaises(ValueError):
                chat.reply(bad, False)
        chat = Conversation("Other", "simple")
        for bad in [" ", "A\rB", "x" * 8193]:
            with self.assertRaises(ValueError):
                chat.reply([bad], False)


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    def bot(self, code, game="Amazons", protocol="simple", delay=0):
        processes = []

        async def launch(*command, **kwargs):
            self.assertEqual(command[-1], sys.executable)
            proc = await START(*command, "-I", "-u", "-c", code, **kwargs)
            if delay:
                await asyncio.sleep(delay)
            processes.append(proc)
            return proc

        mock = patch.object(asyncio, "create_subprocess_exec", launch)
        mock.start()
        self.addCleanup(mock.stop)
        player = engine.Engine(sys.executable, game, protocol)
        self.addAsyncCleanup(player.close)
        return player, processes

    async def test_normal_rebuilds_history_and_filters_secrets(self):
        player, procs = self.bot(f"""
import os
assert not any(k.upper().startswith("BOTZONE_") for k in os.environ)
turn = int(input())
assert input() == "{FIRST}"
if turn == 2:
    assert input() == "{MOVE}" and input() == "{WHITE}"
print("{MOVE}" if turn == 1 else "0 0 1 1 2 2")
""")
        with patch.dict(os.environ, {"BOTZONE_COOKIE": "cookie", "BOTZONE_LOCALAI_KEY": "test"}):
            self.assertEqual(await player.decide(FIRST), MOVE)
            self.assertEqual(await player.decide(WHITE), "0 0 1 1 2 2")
        self.assertFalse(player.persistent)
        self.assertEqual([p.returncode for p in procs], [0, 0])

    async def test_persistent_receives_only_new_request_and_is_stopped(self):
        player, procs = self.bot(f"""
assert [input() for _ in range(4)] == ["1", "{FIRST}", "", ""]
print("{MOVE}")
print("{engine.MARKER}")
assert input() == "{WHITE}"
print("0 0 1 1 2 2")
print("{engine.MARKER}")
input()
""")
        self.assertEqual(await player.decide(FIRST), MOVE)
        self.assertTrue(player.persistent)
        self.assertEqual(await player.decide(WHITE), "0 0 1 1 2 2")
        self.assertEqual(len(procs), 1)
        await player.close()
        self.assertIsNotNone(procs[0].returncode)

    async def test_uncertain_repeated_move_never_reaches_either_process_mode(self):
        for persistent in (False, True):
            with self.subTest(persistent=persistent):
                player, procs = self.bot(f"""
turn = int(input())
assert input() == "{FIRST}"
if turn == 1:
    assert input() == input() == ""
    print("{MOVE}")
    if {persistent}:
        print("{engine.MARKER}")
        assert input() == "{WHITE}"
        print("0 0 1 1 2 2")
        print("{engine.MARKER}")
        input()
else:
    assert turn == 2 and input() == "{MOVE}" and input() == "{WHITE}"
    print("0 0 1 1 2 2")
""")
                platform = Mock()
                platform.poll.side_effect = [(FIRST, None), client.TransportError(), (FIRST, None),
                                             (None, None), (FIRST, None), (WHITE, None), (None, (0, [2, 0]))]
                with patch("asyncio.sleep"), redirect_stderr(io.StringIO()):
                    result = await play.relay(platform, "e" * 24, player, 0, 2)
                self.assertEqual(result["turns"], 2)
                self.assertEqual(len(procs), 1 if persistent else 2)
                self.assertEqual(player.conversation.requests, [FIRST, WHITE])
                self.assertEqual(player.conversation.responses, [MOVE, "0 0 1 1 2 2"])
                self.assertEqual([c.args[1] for c in platform.poll.call_args_list],
                                 [None, MOVE, None, None, None, None, "0 0 1 1 2 2"])
                await player.close()

    async def test_json_normal_preserves_typed_input_and_state_within_match(self):
        player, procs = self.bot("""
import json
data = json.loads(input())
if len(data["requests"]) == 2:
    assert data == dict(requests=[{"hand":[3,4]}, {"turn":2}], responses=[[4]], data="state", globaldata="g")
print(json.dumps(dict(response=[4], data="state", globaldata="g")))
""", "Cards", "json")
        self.assertEqual(await player.decide('{"hand":[3,4]}'), "[4]")
        self.assertEqual(await player.decide('{"turn":2}'), "[4]")
        self.assertEqual(len(procs), 2)

    async def test_json_persistent_coordinates(self):
        player, procs = self.bot(f"""
import json
for i in (0, 1):
    data = json.loads(input())
    if i == 0:
        assert data["requests"][0]["x0"] == -1 and not data["responses"]
    else:
        assert data == dict(x0=6, y0=0, x1=5, y1=0)
    print(json.dumps(dict(response=dict(x0=0, y0=0, x1=1, y1=0))))
    print("{engine.MARKER}")
input()
""", "Ataxx", "json")
        self.assertEqual(await player.decide("-1 -1 -1 -1"), "0 0 1 0")
        self.assertEqual(await player.decide("6 0 5 0"), "0 0 1 0")
        self.assertEqual(len(procs), 1)

    async def test_cancelled_creation_never_polls(self):
        def create(*args):
            asyncio.current_task().cancel()
            return "e" * 24

        api = Mock(create=create)
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(asyncio.CancelledError):
            await asyncio.create_task(play.run_match(api, "Amazons", sys.executable, "simple", [{}, {}], 0))
        self.assertIn("e" * 24, err.getvalue())
        api.poll.assert_not_called()

    async def test_cancelled_poll_does_not_ask_for_or_send_another_move(self):
        def poll(*args):
            asyncio.current_task().cancel()
            return FIRST, None

        api, player = Mock(), Mock()
        api.poll.side_effect = poll
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.create_task(play.relay(api, "e" * 24, player, 0, 2))
        player.decide.assert_not_called()
        api.poll.assert_called_once()

    async def test_native_engine_path_and_process_cleanup(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "棋局 test"
            path.write_bytes(b"not an executable")
            path.chmod(0o700)
            with self.assertRaises(ValueError):
                engine.executable(path)
            if os.name == "nt":
                self.assertEqual(engine.executable(Path(sys.executable)), Path(sys.executable).resolve())
                return
            path.write_bytes(b"#!/bin/sh\r\necho test\r\n")
            with self.assertRaises(ValueError):
                engine.executable(path)
            # The worker inherits stdout even after the shell has exited.
            path.write_text("#!/bin/sh\nread count\nsleep 8 &\necho '" + MOVE + "'\necho '" + engine.MARKER + "'\n",
                            encoding="utf8")
            player = engine.Engine(engine.executable(path), "Amazons", "simple")
            self.addAsyncCleanup(player.close)
            self.assertEqual(await player.decide(FIRST), MOVE)
            proc = player.process
            await asyncio.wait_for(player.close(), 4)
            self.assertTrue(proc.stdout.at_eof())
            self.assertIsNotNone(proc.returncode)

    async def test_cleanup_reaches_workers_after_wrapper_exit(self):
        player, procs = self.bot(f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(10)"],
                 stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=subprocess.DEVNULL)
input()
print("{MOVE}")
print("{engine.MARKER}")
""", delay=.3)
        self.assertEqual(await player.decide(FIRST), MOVE)
        proc, = procs
        async with asyncio.timeout(4):
            while proc.returncode is None:
                await asyncio.sleep(.02)
            self.assertFalse(proc.stdout.at_eof())
            await player.close()
            self.assertTrue(proc.stdout.at_eof())

    async def test_timeout_cleanup(self):
        player, procs = self.bot("import time; time.sleep(30)")
        with patch.object(engine, "TURN_TIMEOUT", 1), self.assertRaisesRegex(ValueError, "timed out"):
            await player.decide(FIRST)
        await player.close()
        self.assertIsNotNone(procs[0].returncode)

    async def test_bad_output_or_exit_is_rejected(self):
        for code in ("pass", "raise SystemExit(1)", "print('x'*300000)",
                     f"print('{engine.MARKER}')", "print('x'*9000)"):
            with self.subTest(code=code):
                player, _ = self.bot(code)
                with self.assertRaises(ValueError):
                    await player.decide(FIRST)
                await player.close()

    async def test_exit_after_marker_is_not_silently_restarted(self):
        player, procs = self.bot(f"print('{MOVE}'); print('{engine.MARKER}')")
        await player.decide(FIRST)
        await procs[0].wait()
        with self.assertRaisesRegex(ValueError, "exited"):
            await player.decide(WHITE)
        self.assertEqual(len(procs), 1)


class SingleMatchTests(unittest.TestCase):
    if os.name == "posix":
        def test_background_shutdown_cannot_forward_a_move(self):
            # Run in an isolated shell-like process with inherited SIGINT ignored.
            code = """
import asyncio, os, runpy, signal, sys
from pathlib import Path
from unittest.mock import Mock
script, sig = sys.argv[1:]
sys.path.insert(0, str(Path(script).parent))
from _botzone.localai import play
signal.signal(signal.SIGINT, signal.SIG_IGN)
def create(*args):
    os.kill(os.getpid(), getattr(signal, sig))
    return "e" * 24
def match(*args):
    api = Mock(create=create)
    try:
        asyncio.run(play.run_match(api, "Amazons", sys.executable, "simple", [{}, {}], 0))
    except KeyboardInterrupt:
        api.poll.assert_not_called()
        return {"stopped": True}
    raise AssertionError("Expected shutdown")
play.play = match
sys.argv = [script, "play", "Amazons", "./player", "simple", "me", "b" * 24]
runpy.run_path(script, run_name="__main__")
"""
            for sig in ("SIGTERM", "SIGHUP"):
                proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, localai.__file__, sig],
                                      capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue(json.loads(proc.stdout)["stopped"])
                self.assertIn(b"e" * 24, proc.stderr)

    def test_three_seat_json_match_through_cli(self):
        account, bot_a, bot_b, copy_a, copy_b, mid = [c * 24 for c in "abcdef"]
        game = dict(game="FightTheLandlord2", game_id="game", min_players=3, max_players=3)
        versions = [dict(game_id="game", version=3, version_id=v, disabled=False) for v in (copy_a, copy_b)]
        code = """
import json
d = json.loads(input())
assert d["requests"][0]["own"] == [3,4]
if len(d["requests"]) == 1:
    assert d["responses"] == []
    print('{"response":1}')
else:
    assert d["responses"] == [1] and d["requests"][1]["history"] == [[],[]]
    print('{"response":[3,4]}')
"""

        async def launch(*command, **kwargs):
            return await START(*command, "-I", "-u", "-c", code, **kwargs)

        responses = [
            (200, mid, None),
            (200, '1 0\n' + mid + '\n{"own":[3,4],"bid":[0]}', None),
            (200, '1 0\n' + mid + '\n{"history":[[],[]]}', None),
            (200, f"0 1\n{mid} 1 3 -1 2 -1", None),
        ]
        args = ["localai.py", "play", game["game"], sys.executable, "json", bot_a, "me", bot_b]
        page = (f'<div id="games"><a href="/user/{account}">Account</a></div>'
                f'<form id="frmLocalAIConfig"><a id="aConnectURL_localai" '
                f'href="/api/{account}/mockKey/localai"></a></form>')
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", args), patch.object(play, "select_game", return_value=game), \
                patch.object(play, "public_bot", side_effect=versions), patch.object(auth, "CAN_SAVE", False), \
                patch.dict(os.environ, BOTZONE_COOKIE="sid=demo"), \
                patch.object(session, "request", return_value=(page.encode(), {})) as get, \
                patch.object(session, "interactive", return_value=False), \
                patch.object(asyncio, "create_subprocess_exec", launch), \
                patch.object(play.Client, "_request", side_effect=responses) as network, \
                redirect_stdout(out), redirect_stderr(err):
            os.environ.pop("BOTZONE_USER_ID", None)
            os.environ.pop("BOTZONE_LOCALAI_KEY", None)
            self.assertEqual(localai.run(localai.main), 0, err.getvalue())
            get.assert_called_once_with("/mybots", cookie="sid=demo")
        self.assertEqual([args.args for args in network.call_args_list], [
            ("runmatch", {"X-Game": game["game"], "X-Player-0": copy_a, "X-Player-1": "me", "X-Player-2": copy_b}),
            ("localai", {}), ("localai", {"X-Match-" + mid: "1"}), ("localai", {"X-Match-" + mid: "[3,4]"}),
        ])
        result = json.loads(out.getvalue())
        self.assertEqual((result["account_id"], result["login_account"], result["key_source"]),
                         (account, account, "online"))
        self.assertEqual((result["seat"], result["rank"], result["turns"]), (1, 1, 2))
        self.assertEqual(result["scores"], [-1, 2, -1])
        self.assertIn(f"Match account {account}. Key source online.", err.getvalue())
        self.assertIn("First local move complete. Running in normal mode.", err.getvalue())
        self.assertIn(result["url"], err.getvalue())
        self.assertNotIn("mockKey", out.getvalue() + err.getvalue())
