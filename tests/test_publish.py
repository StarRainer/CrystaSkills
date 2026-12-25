"""All write scenarios use in-memory clients, including uncertain outcomes."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from test_botzone import BOT, GAME, MID, VER, cli, deploy, headers
from _botzone import forms, publish, storage
from _botzone.session import Uncertain

FORM = f"""<div id="games"></div><form id="frmCreateBot">
<select name="game"><option value="{GAME}" data-enable-simpleio="true">Amazons</option></select>
<select name="extension"><option value="rs">Rust</option></select>
<input name="name"><input name="id"><textarea name="description"></textarea>
<input name="source"><input name="code"><input name="simpleio">
<input name="enable_keep_running"><input name="opensource"></form>"""
ITEM = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Demo</h4></a>'
CODE = b"fn main() {}\n"
LIVE = dict(bot_id=BOT, game_id=GAME, author_id=MID, name="Demo", simple_io=True, persistent=False,
            latest_extension="rs", description="Amazons", open_source=False, version_id=VER, version=0, disabled=False)
SUCCESS = json.dumps(dict(success=True, bot={"_id": BOT})).encode()


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "bundle"
        self.source = Path(tmp.name) / "demo.rs"
        self.source.write_bytes(CODE)
        self.command = ("publish", self.folder, "--author-id", MID)
        self.client = Mock()
        self.client.require.return_value = FORM
        self.real = patch.object(deploy, "Session", return_value=self.client)
        self.real.start()
        self.addCleanup(self.real.stop)
        public = patch.object(publish, "public_bot", return_value=LIVE)
        self.live = public.start()
        self.addCleanup(public.stop)

    def prepare(self, *args):
        return cli(deploy, "prepare", "--source", self.source, "--game", "Amazons",
                   "--language", "rs", "--checked", "--simple-io", "--name", "Demo", "--out", self.folder, *args)

    def test_bundle_preview_reads_only_declared_assets_from_the_pinned_account(self):
        product = self.source.parent / "project"
        assets = {"data/maps/v2/" + name: name.encode() for name in ("a", "b", "c")}
        deploy.write_assets(product, assets)
        code = b"project entry"
        (product / "entry.txt").write_bytes(code)
        deploy.write_json(product / "build.json", dict(
            artifact="entry.txt", language="custom", checked=True, game="Other", bytes=len(code),
            sha256=deploy.digest(code), simple_io=False, persistent=False,
            storage=deploy.describe_assets(assets)))
        cli(deploy, "prepare", "--bundle", product, "--name", "Demo", "--out", self.folder)
        self.client.require.return_value = FORM.replace("Amazons", "Other").replace('"rs"', '"custom"')
        self.client.fetch.side_effect = [(data, {}) for data in assets.values()]
        result = cli(deploy, *self.command, "--dry-run")
        self.assertTrue(result["ready_to_submit"] and result["dry_run"])
        self.assertEqual(result["storage"], deploy.describe_assets(assets))
        self.assertEqual([call.args[0] for call in self.client.fetch.call_args_list],
                         ["/userfiles/maps/v2/" + name for name in "abc"])
        self.assertTrue(all("data" not in call.kwargs for call in self.client.fetch.call_args_list))
        self.assertTrue(all(call.args == (MID,) for call in self.client.require.call_args_list))
        self.client.fetch.side_effect = [(b"other", {})]
        with self.assertRaises(ValueError):
            cli(deploy, *self.command, "--apply")
        self.assertFalse((self.folder / "submission.pending.json").exists())

    def test_defaults_and_preconditions(self):
        self.prepare()
        plan = cli(deploy, *self.command)
        self.assertTrue(plan["dry_run"])
        self.client.require.assert_called_once_with(MID)
        for html in [FORM + ITEM, FORM.replace("rs", "bad"), FORM.replace('name="source"', "")]:
            self.client.require.return_value = html
            with self.assertRaises(ValueError):
                cli(deploy, *self.command, "--apply")
        (self.folder / "submission.rs").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            cli(deploy, *self.command, "--apply")
        self.client.fetch.assert_not_called()
        self.assertFalse((self.folder / "submission.pending.json").exists())

    def test_create_readback_and_duplicate(self):
        self.prepare()
        self.client.require.side_effect = [FORM, FORM + ITEM]
        self.client.fetch.side_effect = [(b"<pre>" + SUCCESS + b"</pre>", {}), (CODE, headers("rs"))]
        receipt = cli(deploy, *self.command, "--apply")
        self.assertEqual(receipt["version_id"], VER)
        self.assertEqual(receipt["compilation"], "unknown")
        create, read = self.client.fetch.call_args_list
        self.assertEqual(create.args, ("/mybots/create",))
        body = create.kwargs["data"]
        self.assertIn(b'name="simpleio"\r\n\r\non', body)
        self.assertIn(CODE, body)
        self.assertNotIn(b'opensource', body)
        self.assertNotIn(b'enable_keep_running', body)
        self.assertEqual(read.args, (f"/mybots/viewsrc/{BOT}/0?download=true",))
        self.assertEqual(cli(deploy, "status", self.folder)["origin"], "script")
        with self.assertRaises(ValueError):
            cli(deploy, *self.command, "--apply")
        self.assertEqual(self.client.fetch.call_count, 2)

    def test_update_requires_current_version_and_preserves_settings(self):
        self.prepare("--bot-id", BOT, "--base-version-id", MID, "--visibility", "private")
        self.client.require.return_value = FORM + ITEM
        for live in (LIVE, dict(LIVE, version_id=MID, open_source=True), dict(LIVE, version_id=MID, author_id=BOT)):
            self.live.return_value = live
            with self.assertRaises(ValueError):
                cli(deploy, *self.command, "--apply")
        self.client.fetch.assert_not_called()
        self.live.side_effect = [dict(LIVE, version_id=MID), dict(LIVE, version=1)]
        self.client.fetch.side_effect = [(SUCCESS, {}), (CODE, headers("rs"))]
        self.assertEqual(cli(deploy, *self.command, "--apply")["version"], 1)
        body = self.client.fetch.call_args_list[0].kwargs["data"]
        self.assertIn(BOT.encode(), body)
        for key in ("name", "game", "extension", "opensource", "simpleio", "enable_keep_running"):
            self.assertNotIn(f'name="{key}"'.encode(), body)

    def test_public_is_explicit(self):
        self.prepare("--visibility", "public")
        with self.assertRaisesRegex(ValueError, "allow-public"):
            cli(deploy, *self.command, "--apply")
        self.client.fetch.assert_not_called()

    def test_timeout_reconcile_without_reposting(self):
        self.prepare()
        self.client.fetch.side_effect = Uncertain()
        for _ in range(2):
            with self.assertRaises(Uncertain):
                cli(deploy, *self.command, "--apply")
        self.assertEqual(self.client.fetch.call_count, 1)
        self.assertTrue(cli(deploy, "status", self.folder)["submission_pending"])
        self.client.require.return_value = FORM + ITEM
        self.client.fetch.side_effect = [(b"other", headers("rs")), (CODE, headers("rs"))]
        with self.assertRaises(Uncertain):
            cli(deploy, *self.command, "--reconcile")
        self.assertFalse((self.folder / "receipt.json").exists())
        self.assertEqual(cli(deploy, *self.command, "--reconcile")["bot_id"], BOT)
        self.assertEqual(sum("data" in call.kwargs for call in self.client.fetch.call_args_list), 1)

    def test_rejected_or_malformed_responses_do_not_echo_server_text(self):
        for raw in [b'{"success":false,"message":"secret"}', b"<html>secret</html>", b'{"success":"secret"}']:
            with self.assertRaises(ValueError) as failure:
                forms.result(raw)
            self.assertNotIn("secret", str(failure.exception))


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.client = Mock()
        self.assets = {"data/other/demo/model.bin": b"model", "data/other/demo/search.cfg": b"config"}
        deploy.write_assets(self.folder, self.assets)
        self.manifest = dict(data_version="demo", storage=deploy.describe_assets(self.assets))

    def test_listing_requires_real_path_and_quota(self):
        self.client.html.return_value = """
        <a href="/userfiles"><span class="glyphicon-folder-open"></span></a>
        <input name="path" value="/amazons"><span id="lblFolderSize">4</span><span id="lblMaxSize">80</span>
        <a href="/userfiles/amazons/demo"><span class="glyphicon glyphicon-folder-open"></span></a>
        <a href="/userfiles/amazons/demo.bin"><span class="glyphicon glyphicon-file"></span></a>"""
        value = storage.listing(self.client, "amazons")
        self.assertEqual(value["available_bytes"], 76)
        self.assertEqual(value["entries"], {"demo": "folder", "demo.bin": "file"})
        for bad in ("other", "../x", "/path", "x\\y", "x%2Fy"):
            with self.assertRaises(ValueError):
                storage.listing(self.client, bad)

    def test_upload_dry_run_capacity_reuse_and_conflict(self):
        listing = dict(available_bytes=8, entries={})
        with patch.object(storage, "listing", return_value=listing):
            with self.assertRaises(ValueError):
                storage.upload(self.client, self.folder, self.manifest, True)
            listing.update(available_bytes=31)
            preview = storage.upload(self.client, self.folder, self.manifest, False)
            self.assertEqual(preview["bytes_required"], 11)
            self.client.fetch.assert_not_called()
            listing.update(entries={"other": "folder", "demo": "folder", "model.bin": "file"})
            self.client.fetch.return_value = (b"other", {})
            with self.assertRaises(ValueError):
                storage.upload(self.client, self.folder, self.manifest, True)
            self.client.fetch.return_value = (b"model", {})
            plan = storage.upload(self.client, self.folder, self.manifest, False)
            self.assertEqual(plan["new_files"], ["search.cfg"])
            self.assertFalse(any(c.kwargs.get("data") for c in self.client.fetch.call_args_list))

    def test_new_directory_upload_and_readback(self):
        self.client.fetch.side_effect = [(b'{"success":true}', {})] * 4 + [(b"model", {}), (b"config", {})]
        with patch.object(storage, "listing", return_value=dict(available_bytes=32, entries={})):
            result = storage.upload(self.client, self.folder, self.manifest, True)
        self.assertTrue(result["downloads_match"])
        paths = [c.args[0] for c in self.client.fetch.call_args_list]
        self.assertEqual(paths[:4], ["/userfile/newfolder"] * 2 + ["/userfile/uploadfile"] * 2)
        self.assertEqual(paths[4:], ["/userfiles/other/demo/model.bin", "/userfiles/other/demo/search.cfg"])

    def test_chunk_protocol_and_safe_download(self):
        self.client.fetch.side_effect = [(b"", {}), (b'{"success":true}', {}), (b"model", {}), (b"config", {})]
        with patch.object(storage, "CHUNK", 4):
            storage.send_file(self.client, "amazons/demo", "model.bin", b"123456789")
        first, last = self.client.fetch.call_args_list
        self.assertIn(b'1234\r\n', first.kwargs["data"])
        self.assertIn(b'56789\r\n', last.kwargs["data"])
        self.assertIn(b'name="resumableChunkNumber"\r\n\r\n2', last.kwargs["data"])
        self.assertIn(b'name="path"\r\n\r\n/amazons/demo', last.kwargs["data"])
        out = self.folder / "new"
        storage.readback(self.client, self.manifest, out)
        self.assertEqual((out / "search.cfg").read_bytes(), b"config")
