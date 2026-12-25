"""Offline behavioral tests. No live Botzone login or network calls."""

import importlib.util
import json
import os
import sys
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/botzone/scripts'))
from _botzone import NoRedirect, get, leaderboard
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


ranking, history, matches, deploy = map(skill, ["ranking", "history", "matches", "deploy"])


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

    def test_cross_page_and_invalid_rank(self):
        pages = [[item(i) for i in range(1, 31)], [item(31)]]
        with patch.object(leaderboard, "select_game", return_value={"game_id": GAME}), \
                patch.object(leaderboard, "fetch", side_effect=pages):
            data = ranking.query(GAME, 3, start=30)
            self.assertEqual([b["rank"] for b in data["bots"]], [30, 31])
        with self.assertRaises(ValueError):
            leaderboard.leaders([item(3)], 1)


class HistoryTests(unittest.TestCase):
    def test_fail_closed(self):
        with patch.dict(os.environ, {"BOTZONE_COOKIE": ""}), patch("_botzone.build_opener") as opener:
            for path in ["/mybots", "//example.org/mybots", "/match/" + MID]:
                with self.assertRaises(ValueError):
                    get(path, private=True)
            opener.assert_not_called()
        self.assertIsNone(NoRedirect().redirect_request(None))
        with patch.object(history, "get") as request:
            with self.assertRaises(ValueError):
                history.download({"open_source": False}, {}, False)
            request.assert_not_called()

    def test_private_list_and_ownership(self):
        html = f"""<a class="botlistitem" data-botid="{BOT}" data-gameid="{GAME}" data-opensrc="false">
        <h4 itemprop="name">sample</h4><span itemprop="version">0</span></a>"""
        with patch.object(history, "page", return_value=html) as read:
            profile = cli(history, "list", "--mine")
            self.assertEqual(profile["bots"][0]["version"], 0)
            with self.assertRaises(ValueError):
                history.details(VER, True)
            self.assertEqual(read.call_count, 2)

    def test_lookup_diff_and_export(self):
        detail = dict(bot_id=BOT, open_source=True, versions=[
            dict(version=0, version_id=VER), dict(version=1, version_id=MID)])
        self.assertEqual(history.find_version(detail, MID)["version"], 1)
        with self.assertRaises(ValueError):
            history.find_version(detail, "2")
        def fetch(path, private):
            h = headers()
            if "/1?" in path:
                h.replace_header("Content-Disposition", "attachment; filename=" + MID + ".rs")
                return b"new\n", h
            return b"old\n", h
        with patch.object(history, "details", return_value=detail), \
                patch.object(history, "get", side_effect=fetch), TemporaryDirectory() as tmp:
            delta = cli(history, "diff", BOT, "0", "latest")
            self.assertIn("-old\n+new", delta["diff"])
            cli(history, "export", BOT, "--dir", tmp, "--all")
            self.assertEqual((Path(tmp) / BOT / "v1.rs").read_bytes(), b"new\n")
            with self.assertRaises(FileExistsError):
                cli(history, "export", BOT, "--dir", tmp, "--all")

    def test_owner_page_without_schema_props(self):
        html = f"""<a class="botlistitem" data-id="{BOT}" data-gameid="{GAME}">
        <h4>sample</h4><p class="botversion">最新版本：<span>3</span></p>
        <p class="botdesc">notes</p></a>"""
        with patch.object(history, "page", return_value=html):
            bot, = cli(history, "list", "--mine", "--name", "sample")["bots"]
            self.assertEqual((bot["bot_id"], bot["version"], bot["description"]), (BOT, 3, "notes"))

    def test_wrong_download(self):
        with patch.object(history, "get", return_value=(b"some code", headers())):
            with self.assertRaises(ValueError):
                history.download(dict(open_source=True, bot_id=BOT), dict(version=2, version_id=MID), False)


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


class DeployTests(unittest.TestCase):
    def test_preparation_and_tampering(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.py"
            out = Path(tmp) / "version"
            src.write_text("print(1)", encoding="utf8")
            args = ["prepare", "--source", src, "--language", "py36", "--checked", "--out", out, "--game", "Ataxx", "--name", "sample"]
            result = cli(deploy, *args)
            self.assertEqual(result["visibility"], "private")
            self.assertEqual(result["checks"], "manual")
            with self.assertRaises(ValueError):
                cli(deploy, *args)
            receipt = cli(deploy, "record", out, "--bot-id", BOT, "--version", 0, "--version-id", VER)
            self.assertEqual(receipt["sha256"], result["sha256"])
            Path(result["path"]).write_bytes(b"new")
            with self.assertRaises(ValueError):
                cli(deploy, "verify", out)

    def test_release_description_and_independent_status(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.py"
            out = Path(tmp) / "release"
            src.write_text("print(1)", encoding="utf8")
            args = ["prepare", "--source", src, "--language", "py36", "--checked", "--out", out, "--game", "Ataxx", "--name", "Demo"]
            for bad in ("", "  ", "x" * 101):
                with self.assertRaises(ValueError):
                    cli(deploy, *args, "--description", bad)
            prepared = cli(deploy, *args)
            self.assertEqual(prepared["description"], "Ataxx")
            self.assertTrue(prepared["ready_to_submit"])
            self.assertFalse(cli(deploy, "status", out)["created"])
            observe = ["observe", out, "--version-id", VER]
            with self.assertRaises(ValueError):
                cli(deploy, *observe, "--compilation", "passed")
            record = ["record", out, "--bot-id", BOT, "--version", 0, "--version-id", VER]
            receipt = cli(deploy, *record)
            self.assertTrue(receipt["created"])
            self.assertEqual(receipt["compilation"], "unknown")
            self.assertEqual(receipt["runtime"], "unknown")
            with self.assertRaises(FileExistsError):
                cli(deploy, *record)
            with self.assertRaises(ValueError):
                cli(deploy, "observe", out, "--version-id", GAME, "--compilation", "passed")
            with self.assertRaises(ValueError):
                cli(deploy, *observe, "--runtime", "passed")
            cli(deploy, *observe, "--compilation", "pending")
            compiled = cli(deploy, *observe, "--compilation", "passed")
            self.assertEqual(compiled["runtime"], "unknown")
            status = cli(deploy, *observe, "--runtime", "failed", "--match-id", GAME)
            self.assertEqual(status["match_id"], GAME)
            self.assertEqual(status["runtime"], "failed")
            self.assertEqual(status["compilation"], "passed")
            self.assertEqual(status["observations"], 3)
            self.assertEqual(status, cli(deploy, "status", out))
            self.assertEqual(receipt, json.loads((out / "receipt.json").read_text(encoding="utf8")))
            manifest = out / "manifest.json"
            data = json.loads(manifest.read_text(encoding="utf8"))
            data["description"] = " "
            manifest.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaises(ValueError):
                cli(deploy, "verify", out)
            old = deploy.preflight(data)
            self.assertFalse(old["description_valid"])
            self.assertFalse(old["ready_to_submit"])

    def test_storage_release_and_readback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "submission"
            bundle = root / "product"
            bundle.mkdir()
            expected = b"opaque settings"
            items = {"data/puzzle/demo1/lookup": b"opaque data", "data/puzzle/demo1/options.txt": expected}
            deploy.write_assets(bundle, items)
            source = b"arbitrary project output"
            (bundle / "entry.ext").write_bytes(source)
            build = dict(artifact="entry.ext", bytes=len(source), sha256=deploy.digest(source),
                         game="Puzzle", language="some_compiler", checked=True, simple_io=False, persistent=True,
                         storage=deploy.describe_assets(items))
            deploy.write_json(bundle / "build.json", build)
            prepared = cli(deploy, "prepare", "--bundle", bundle, "--out", out, "--name", "Demo")
            self.assertEqual(prepared, cli(deploy, "verify", out))
            self.assertEqual((out / "entry.ext").read_bytes(), source)
            stage = out / "data/puzzle/demo1"
            verify = ["verify", out, "--download-dir"]
            with self.assertRaises(ValueError):
                cli(deploy, *verify, stage)
            for file in (stage / "options.txt", stage / "lookup"):
                original = file.read_bytes()
                (root / file.name).write_bytes(original)
                file.write_bytes(original[:-1] + b"X")
                with self.assertRaises(ValueError):
                    cli(deploy, "verify", out)
                file.unlink()
                with self.assertRaises(ValueError):
                    cli(deploy, "verify", out)
                file.write_bytes(original)
            self.assertEqual(prepared["download_status"], "unchecked")
            self.assertFalse(prepared["ready_to_submit"])
            complete = cli(deploy, *verify, root)
            self.assertTrue(complete["downloads_match"])
            self.assertTrue(complete["content_matches"])
            self.assertTrue(complete["ready_to_submit"])
            self.assertEqual(complete["download_status"], "complete")
            cfg = root / "options.txt"
            pending = cfg.with_suffix(".txt.crdownload")
            cfg.unlink()
            pending.write_bytes(expected)
            checks = cli(deploy, *verify, root)
            self.assertTrue(checks["content_matches"])
            self.assertFalse(checks["downloads_match"])
            self.assertFalse(checks["ready_to_submit"])
            self.assertEqual(checks["download_status"], "pending")
            pending.write_bytes(expected[:8])
            self.assertFalse(cli(deploy, *verify, root)["content_matches"])
            pending.write_bytes(expected)
            unnamed = root / "Unconfirmed 123.crdownload"
            pending.unlink()
            unnamed.write_bytes(expected)
            with self.assertRaises(ValueError):
                cli(deploy, *verify, root)
            with self.assertRaises(ValueError):
                cli(deploy, *verify, root, "--download-as", "options.txt", "../" + unnamed.name)
            chosen = cli(deploy, *verify, root, "--download-as", "options.txt", unnamed.name)
            self.assertTrue(chosen["content_matches"])
            self.assertEqual(chosen["download_status"], "pending")
            self.assertFalse(chosen["downloads_match"])
            self.assertTrue(unnamed.exists())
            unnamed.unlink()
            cfg.write_bytes(expected)
            (root / "options.txt").write_bytes(expected[::-1])
            with self.assertRaises(ValueError):
                cli(deploy, *verify, root)
            receipt = cli(deploy, "record", out, "--bot-id", BOT, "--version", 0, "--version-id", VER)
            self.assertEqual(receipt["storage"], prepared["storage"])
            manifest = out / "manifest.json"
            for patch in ({"data_version": "different"}, {"storage": []},
                          {"storage": [{"path": "../outside"}]}):
                manifest.write_text(json.dumps({**prepared, **patch}), encoding="utf8")
                with self.assertRaises(ValueError):
                    cli(deploy, "verify", out)

    def test_size_and_encoding(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "demo.rs"
            for bad in (b"", b"\xff", b"\0", b"x" * (deploy.LIMIT + 1)):
                src.write_bytes(bad)
                with self.assertRaises(ValueError):
                    deploy.read_source(src)


if __name__ == "__main__":
    unittest.main()
