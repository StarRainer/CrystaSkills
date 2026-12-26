"""Offline behavioral tests. No live Botzone login or network calls."""

import importlib.util
import io
import json
import os
import sys
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/botzone/scripts'))
from _botzone import NoRedirect, bots, get, leaderboard
from _botzone.catalog import Row, Tables, resolve

ROOT = Path(__file__).resolve().parents[1]
BOT = "a" * 24
GAME = "b" * 24
VER = "c" * 24
MID = "d" * 24


def skill(name):
    path = ROOT / "skills/botzone/scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ladder_cli, bot_cli, matches = map(skill, ["ladder", "bot", "matches"])


def cli(module, *args):
    with patch.object(sys, "argv", ["script", *map(str, args)]):
        return module.main()


def item(n):
    return Row(bot_id=f"{n:024x}", copy_id=f"{n+100:024x}",
               cells=[str(n), "name", "author", "1000.2", "desc", "0"],
               props=[None, "name", "author", None, None, "version"])


def headers(ext="cpp17"):
    h = Message()
    h["Content-Disposition"] = "attachment; filename=" + VER + "." + ext
    h["Content-Type"] = "application/octet-stream"
    return h


class RankingTests(unittest.TestCase):
    def test_chinese_and_ambiguous(self):
        games = [dict(game="Amazons", label="亚马逊棋", game_id=GAME),
                 dict(game="Go", label="围棋", game_id=BOT)]
        self.assertEqual(resolve(games, " 亚马逊棋 ")["game_id"], GAME)
        with self.assertRaises(ValueError):
            resolve(games, "棋")

    def test_parse(self):
        table = Tables()
        table.feed(f"""<tr data-botid="{BOT}"><td>1</td><td itemprop="name">x</td>
        <td itemprop="author"><a href="/account/{GAME}">alice</a></td>
        <td>1000</td><td>x &amp; y</td><td itemprop="version">0</td>
        <td><button name="btnViewSource" class="disabled"><span class="ext">.rs</span></button>
        <button class="btnCopyID" onclick="Botzone.copy('{VER}')"></button></td></tr>""")
        first, = leaderboard.leaders(table.rows, 1)
        self.assertEqual((first["extension"], first["author_id"], first["description"]), ("rs", GAME, "x & y"))
        self.assertFalse(first["open_source"])
        self.assertEqual((first["bot_id"], first["copy_id"]), (BOT, VER))

    def test_game_lookup_is_internal_and_never_requires_login(self):
        game = Row(game_id=GAME, cells=["Amazons (亚马逊棋)", "2"], props=["name", "numberOfPlayers"])
        page = [item(n) for n in range(1, 31)]
        with patch.object(ladder_cli, "Session", side_effect=AssertionError("Unexpected login")), \
                patch("_botzone.catalog.fetch", return_value=[game]) as catalog, \
                patch.object(leaderboard, "fetch", return_value=page) as get_page:
            default = cli(ladder_cli, "board", "Amazons")
            catalog.assert_called_once_with("/games")
            self.assertEqual((default["game_id"], default["label"]), (GAME, "亚马逊棋"))
            self.assertEqual((default["min_players"], default["max_players"]), (2, 2))
            self.assertEqual([b["rank"] for b in default["bots"]], list(range(1, 11)))
            exact = cli(ladder_cli, "board", GAME, 30, 30)
            self.assertEqual([b["rank"] for b in exact["bots"]], [30])
            with self.assertRaisesRegex(ValueError, "中文名、英文名或游戏 ID"):
                cli(ladder_cli, "board", "missing")
            self.assertEqual(get_page.call_count, 2)

    def test_removed_games_command_never_fetches(self):
        with patch("_botzone.catalog.fetch") as fetch, patch("sys.stderr", io.StringIO()), \
                self.assertRaises(SystemExit) as error:
            cli(ladder_cli, "games")
        self.assertEqual(error.exception.code, 2)
        fetch.assert_not_called()

    def test_chinese_range_across_pages_and_duplicate_detection(self):
        catalog = f'<tr><td itemprop="name"><a href="/game/ranklist/{GAME}">Amazons (亚马逊棋)</a></td></tr>'

        def html(first):
            return "".join(
                f"""<tr data-botid="{n:024x}"><td>{n}</td><td itemprop="name">Bot</td>
                <td itemprop="author">player</td><td>1000</td><td></td><td itemprop="version">0</td>
                <td><button class="btnCopyID" onclick="Botzone.copy('{n+100:024x}')"></button></td></tr>"""
                for n in range(first, first + 30))

        path = "/game/ranklist/" + GAME
        pages = {"/games": catalog, path: html(1), path + "?page=1": html(31)}
        with patch("_botzone.catalog.page", side_effect=pages.__getitem__) as fetch:
            result = cli(ladder_cli, "board", "亚马逊棋", 26, 40)
            self.assertEqual([b["rank"] for b in result["bots"]], list(range(26, 41)))
            self.assertEqual(fetch.call_count, 3)
            pages[path + "?page=1"] = html(31).replace(f"{31:024x}", f"{30:024x}")
            with self.assertRaisesRegex(ValueError, "跨页"):
                cli(ladder_cli, "board", "亚马逊棋", 26, 40)

    def test_invalid_range_stops_before_lookup(self):
        with patch.object(leaderboard, "select_game") as lookup, patch("sys.stderr", io.StringIO()):
            for bounds in [(5,), (0, 1), (2, 1), (-1, 3)]:
                with self.subTest(bounds=bounds), self.assertRaises(SystemExit):
                    cli(ladder_cli, "board", GAME, *bounds)
            lookup.assert_not_called()

    def test_cross_page_and_invalid_rank(self):
        pages = [[item(i) for i in range(1, 31)], [item(31)]]
        with patch.object(leaderboard, "select_game", return_value={"game_id": GAME}), \
                patch.object(leaderboard, "fetch", side_effect=pages):
            data = cli(ladder_cli, "board", GAME, 30, 32)
            self.assertEqual((data["requested"], data["returned"]), (3, 2))
            self.assertEqual([b["rank"] for b in data["bots"]], [30, 31])
        with self.assertRaises(ValueError):
            leaderboard.leaders([item(3)], 1)


class BotQueries(unittest.TestCase):
    def test_fail_closed(self):
        with patch.dict(os.environ, {"BOTZONE_COOKIE": ""}), patch("_botzone.build_opener") as opener:
            for path in ["/mybots", "//example.org/mybots", "/match/" + MID]:
                with self.assertRaises(ValueError):
                    get(path, private=True)
            opener.assert_not_called()
        self.assertIsNone(NoRedirect().redirect_request(None))
        with patch.object(bots, "get") as request:
            with self.assertRaises(ValueError):
                bots.download({"open_source": False}, {}, False)
            request.assert_not_called()

    def test_private_list_and_ownership(self):
        html = f"""<a class="botlistitem" data-botid="{BOT}" data-gameid="{GAME}" data-opensrc="false">
        <h4 itemprop="name">sample</h4><span itemprop="version">0</span></a>"""
        with patch.object(bots, "page", return_value=html) as read:
            profile = cli(bot_cli, "list")
            self.assertEqual(profile["bots"][0]["version"], 0)
            with self.assertRaises(ValueError):
                bots.details(VER, True)
            self.assertEqual(read.call_count, 2)

    def test_lookup_diff_and_export(self):
        detail = dict(bot_id=BOT, open_source=True, versions=[
            dict(version=0, version_id=VER), dict(version=1, version_id=MID)])
        self.assertEqual(bot_cli.find_version(detail, MID)["version"], 1)
        with self.assertRaises(ValueError):
            bot_cli.find_version(detail, "2")
        def fetch(path, private):
            h = headers()
            if "/1?" in path:
                h.replace_header("Content-Disposition", "attachment; filename=" + MID + ".rs")
                return b"new\n", h
            return b"old\n", h
        with patch.object(bots, "details", return_value=detail), \
                patch.object(bots, "get", side_effect=fetch), TemporaryDirectory() as tmp:
            delta = cli(bot_cli, "diff", BOT, "0", "latest")
            self.assertIn("-old\n+new", delta["diff"])
            cli(bot_cli, "export", BOT, tmp, "all")
            self.assertEqual((Path(tmp) / BOT / "v1.rs").read_bytes(), b"new\n")
            with self.assertRaises(FileExistsError):
                cli(bot_cli, "export", BOT, tmp, "all")

    def test_info_and_filtered_versions_are_public(self):
        raw = dict(_id=BOT, game=dict(_id=GAME, name="Ataxx"), name="Demo", user=dict(_id=MID, name="A"),
                   versions=[dict(_id=VER), dict(_id=GAME, disabled=False)], enable_keep_running=True)
        with patch.object(bots, "page", return_value=json.dumps(dict(success=True, bot=raw))) as fetch:
            latest = cli(bot_cli, "info", BOT)
            self.assertEqual((latest["version_id"], latest["version"], latest["persistent"]), (GAME, 1, True))
            self.assertNotIn("versions", latest)
            result = cli(bot_cli, "versions", BOT, "0")
            self.assertEqual([v["version_id"] for v in result["versions"]], [VER])
            self.assertTrue(all(call.args == ("/mybots/detail/" + BOT, False) for call in fetch.call_args_list))

    def test_anonymous_list_and_source_destination(self):
        html = f'<a class="botlistitem" data-id="{BOT}" data-gameid="{GAME}"><h4>Demo</h4></a>'
        with patch.object(bots, "page", return_value=html) as read:
            self.assertEqual(cli(bot_cli, "list", MID)["bots"][0]["name"], "Demo")
            read.assert_called_once_with("/account/" + MID, private=False)
        detail = dict(bot_id=BOT, open_source=False, versions=[dict(version=0, version_id=VER)])
        with patch.object(bots, "details", return_value=detail), TemporaryDirectory() as tmp, \
                patch.object(bots, "get", return_value=(b"content", headers())) as fetch:
            out = Path(tmp) / "v0.cpp"
            with self.assertRaises(ValueError):
                cli(bot_cli, "source", BOT, "0", out)
            fetch.assert_not_called()
            result = cli(bot_cli, "source", BOT, "latest", out, "--private")
            self.assertNotIn("code", result)
            self.assertEqual(out.read_bytes(), b"content")
            with self.assertRaises(FileExistsError):
                cli(bot_cli, "source", BOT, VER, out, "--private")

    def test_owner_page_without_schema_props(self):
        html = f"""<a class="botlistitem" data-id="{BOT}" data-gameid="{GAME}">
        <h4>sample</h4><p class="botversion">最新版本：<span>3</span></p>
        <p class="botdesc">notes</p></a>"""
        with patch.object(bots, "page", return_value=html):
            bot, = cli(bot_cli, "list", "--name", "sample")["bots"]
            self.assertEqual((bot["bot_id"], bot["version"], bot["description"]), (BOT, 3, "notes"))

    def test_wrong_download(self):
        with patch.object(bots, "get", return_value=(b"some code", headers())):
            with self.assertRaises(ValueError):
                bots.download(dict(open_source=True, bot_id=BOT), dict(version=2, version_id=MID), False)


class MatchTests(unittest.TestCase):
    def test_summary_without_debug(self):
        turns = [{"output": {"command": "request"}},
                 {"0": {"time": 89, "verdict": "OK", "debug": "arbitrary"},
                  "1": {"verdict": "TLE"}},
                 {"output": {"command": "finish", "content": {"0": 2, "1": 0}}}]
        page = 'playerNames = [{"name":"a"},{"name":"b"}];\nvar _rawLogJSON = ' + json.dumps(json.dumps(turns))
        result = matches.analyze(page, MID, True)
        self.assertEqual(result["actions"], 2)
        self.assertEqual(result["players"][0]["median_ms"], 89)
        self.assertIsNone(result["players"][1]["median_ms"])
        self.assertNotIn("debug", result["turns"][0])
        self.assertEqual(matches.analyze(page, MID, debug=True)["turns"][0]["debug"], "arbitrary")
        with self.assertRaises(ValueError):
            matches.analyze(page.replace("finish", "request"), MID)

    def test_player_matching(self):
        html = f"""<tr><td>now</td><td>Ataxx</td><td>已完成</td><td>
        <div class="matchresult botblock"><div class="score">2</div>
        <a class="smallusername">foo</a><a class="botname">test <span class="version">0</span></a>
        <a href="/game/ranklist/{GAME}/{BOT}"></a></div>
        <div class="matchresult"><div class="score">0</div><a class="username">test</a></div>
        </td><td><a href="/match/{MID}">Replay</a></td></tr>"""
        with patch.object(matches, "page", return_value=html):
            result = cli(matches, "list", "--bot", BOT, "--version", "0")
            self.assertEqual(result["two_player_results"][0]["wins"], 1)
            self.assertEqual(cli(matches, "list", "--bot", BOT, "--version", "1")["returned"], 0)
        self.assertIsNone(matches.result_for([{"score": 1}] * 3, 0))
