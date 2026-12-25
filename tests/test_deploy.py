"""Exercise the handoff from unrelated projects without compilers or account access."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_botzone import BOT, MID, VER, cli, deploy
from _botzone import storage


class ProjectHandoff(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "release"
        self.product = self.root / "input"
        self.product.mkdir()
        self.source = self.product / "player.txt"
        code = b"project-supplied text"
        self.source.write_bytes(code)
        self.build = dict(game="Example", language="custom", artifact=self.source.name,
                          simple_io=True, persistent=False, checked=True, bytes=len(code),
                          sha256=deploy.digest(code))
        self.args = ("prepare", "--bundle", self.product, "--name", "Demo", "--out", self.out)

    def describe(self, **changes):
        data = json.dumps({**self.build, **changes})
        (self.product / "build.json").write_text(data, encoding="utf8")

    def test_project_cannot_select_target_or_request_execution(self):
        self.describe(visibility="public", bot_id=BOT, name="other", command="unused")
        (self.product / "unused.txt").write_text("unrelated", encoding="utf8")
        with patch("subprocess.Popen", side_effect=AssertionError), patch.object(deploy, "Session") as client:
            result = cli(deploy, *self.args)
            self.assertTrue(cli(deploy, "verify", self.out)["ready_to_submit"])
            client.assert_not_called()
        self.assertEqual((result["name"], result["visibility"], result["bot_id"]), ("Demo", "private", None))
        self.assertEqual({p.name for p in self.out.iterdir()}, {"manifest.json", ".gitignore", "player.txt"})
        self.assertEqual(cli(deploy, "status", self.out)["local_check"], "project")
        saved = self.out / "manifest.json"
        saved.write_text(json.dumps(dict(result, persistent=True)), encoding="utf8")
        with self.assertRaises(ValueError):
            cli(deploy, "verify", self.out)

    def test_update_requires_both_ids_and_verified_visibility(self):
        self.describe()
        for options in (["--bot-id", BOT], ["--base-version-id", VER],
                        ["--bot-id", BOT, "--base-version-id", BOT, "--visibility", "private"],
                        ["--bot-id", BOT, "--base-version-id", VER]):
            with self.subTest(options=options), self.assertRaises(ValueError):
                cli(deploy, *self.args, *options)
        self.assertFalse(self.out.exists())

    def test_changed_visibility_is_not_inherited(self):
        self.describe()
        cli(deploy, *self.args)
        cli(deploy, "record", self.out, "--bot-id", BOT, "--version", 0, "--version-id", VER)
        saved = self.out / "manifest.json"
        manifest = json.loads(saved.read_text(encoding="utf8"))
        manifest["visibility"] = "public"
        saved.write_text(json.dumps(manifest), encoding="utf8")
        with self.assertRaises(ValueError):
            cli(deploy, "prepare", "--bundle", self.product, "--from-release", self.out, "--out", self.root / "new")

    def test_no_override_of_project_checks_or_protocol(self):
        self.describe()
        for options in (["--checked"], ["--persistent"], ["--game", "Other"], ["--language", "wrong"]):
            with self.subTest(options=options), self.assertRaises(ValueError):
                cli(deploy, *self.args, *options)
        for changes in (dict(checked=False), dict(checked="true"), dict(persistent=1),
                        dict(bytes=0), dict(sha256="0" * 64), dict(artifact="../player.txt")):
            self.describe(**changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                cli(deploy, *self.args)
        self.assertFalse(self.out.exists())

    def test_standalone_source_requires_separate_confirmation(self):
        result = cli(deploy, "prepare", "--source", self.source, "--out", self.out, "--name", "Demo",
                     "--game", "Example", "--language", "custom")
        self.assertFalse(result["ready_to_submit"])
        with patch.object(deploy, "Session") as client, self.assertRaises(ValueError):
            cli(deploy, "publish", self.out, "--author-id", MID, "--apply")
        client.assert_not_called()

    def test_generic_resources_and_version_pinning(self):
        assets = {"data/openings/one/" + name: name.encode() for name in ("a", "b.tbl", "c.db")}
        deploy.write_assets(self.product, assets)
        items = deploy.describe_assets(assets)
        self.describe(storage=items)
        result = cli(deploy, *self.args)
        self.assertFalse(result["ready_to_submit"])
        with patch.object(storage, "listing", return_value=dict(entries={}, available_bytes=64)):
            plan = storage.upload(None, self.out, result, False)
        self.assertEqual(plan["directory"], "openings/one")
        self.assertEqual(plan["new_files"], ["a", "b.tbl", "c.db"])
        cli(deploy, "record", self.out, "--bot-id", BOT, "--version", 0, "--version-id", VER)
        update = ("prepare", "--bundle", self.product, "--from-release", self.out, "--out", self.root / "next")
        with self.assertRaises(ValueError):
            cli(deploy, *update)
        new_assets = {name.replace("/one/", "/two/"): data for name, data in assets.items()}
        deploy.write_assets(self.product, new_assets)
        self.describe(storage=deploy.describe_assets(new_assets))
        self.assertEqual(cli(deploy, *update)["base_version_id"], VER)

    def test_reject_invalid_resources_before_staging(self):
        files = {"data/v1/a": b"x", "data/v2/b": b"y"}
        deploy.write_assets(self.product, files)
        first, second = deploy.describe_assets(files)
        for bad in ("../x", "/data/v1/a", "data/../a", "data/v1/x:y", "data/v1/CON", "data/v1/a.part"):
            self.describe(storage=[dict(first, path=bad)])
            with self.subTest(name=bad), self.assertRaises(ValueError):
                cli(deploy, *self.args)
        for items in ([first, second], [first, first], [dict(first, bytes=2)], [dict(first, sha256="bad")]):
            self.describe(storage=items)
            with self.assertRaises(ValueError):
                cli(deploy, *self.args)
        self.assertFalse(self.out.exists())

    def test_original_assets_cannot_count_as_downloads(self):
        assets = {"data/v1/table": b"sample"}
        deploy.write_assets(self.product, assets)
        self.describe(storage=deploy.describe_assets(assets))
        cli(deploy, *self.args)
        check = ("verify", self.out, "--download-dir")
        for original in (self.product, self.out):
            with self.assertRaises(ValueError):
                cli(deploy, *check, original / "data/v1")
        separate = self.root / "readback"
        separate.mkdir()
        (separate / "table").write_bytes(b"sample")
        self.assertTrue(cli(deploy, *check, separate)["downloads_match"])

    def test_duplicate_check_declaration(self):
        content = json.dumps(self.build).replace('"checked": true', '"checked": false, "checked": true')
        (self.product / "build.json").write_text(content, encoding="utf8")
        with self.assertRaises(ValueError):
            cli(deploy, *self.args)
        self.assertFalse(self.out.exists())

    def test_read_legacy_receipt_and_use_as_baseline(self):
        old = self.root / "old"
        old.mkdir()
        code = self.source.read_bytes()
        (old / "submission.txt").write_bytes(code)
        manifest = dict(self.build, name="Demo", visibility="private", description="test",
                        artifact="submission.txt", bot_id=None, project=True, checks="compiled+opening")
        manifest.pop("checked")
        deploy.write_json(old / "manifest.json", manifest)
        deploy.write_json(old / "receipt.json", dict(bot_id=BOT, version_id=VER, version=2,
                                                     sha256=manifest["sha256"]))
        before = (old / "receipt.json").read_bytes()
        self.assertEqual(cli(deploy, "status", old)["version"], 2)
        self.describe()
        self.assertEqual(cli(deploy, *self.args, "--from-release", old)["base_version_id"], VER)
        self.assertEqual((old / "receipt.json").read_bytes(), before)
