"""Exercise account storage without a project, credentials or a network connection."""

import hashlib
import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, quote

from cli_helpers import MID, cli, skill
from storage_site import SUCCESS, listing
from _botzone import forms, storage
from _botzone.session import Session, Uncertain

command = skill("storage")


class AccountStorage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / "test.txt"
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        location = patch("_botzone.session.location", return_value=Path(state.name) / "session")
        location.start()
        self.addCleanup(location.stop)
        self.data = b"hello"
        self.local.write_bytes(self.data)
        self.remote = "demo/test.txt"
        self.out = self.root / "copy.txt"
        self.client = Mock(spec=Session)
        self.client.identity.return_value = {"account_id": MID}
        session = patch.object(command, "Session", return_value=self.client)
        session.start()
        self.addCleanup(session.stop)

    def invoke(self, *args):
        return cli(command, *args)

    def upload(self, *args):
        return self.invoke("upload", self.local, self.remote, *args)

    def execute_upload(self, *, reuse=False):
        plan = self.upload()
        self.assertNotIn("preview_id", plan)
        self.assertEqual(plan["reused"], reuse)
        return self.upload("--apply", MID)

    def test_upload_cannot_take_a_preview_made_during_account_check(self):
        def account_check(account):
            with self.assertRaisesRegex(ValueError, "Another process"):
                self.upload()

        self.client.require.side_effect = account_check
        self.client.html.return_value = listing()
        with self.assertRaisesRegex(ValueError, "Preview this operation first"):
            self.upload("--apply", MID)
        self.client.require.assert_called_once_with(MID)
        self.client.fetch.assert_not_called()

    def test_expired_preview_and_changed_launcher_never_authorize_upload(self):
        self.client.html.return_value = listing()
        with patch.dict("os.environ", clear=True):
            with patch("os.getppid", return_value=123), patch("time.time", return_value=10):
                self.upload()
            with patch("os.getppid", return_value=456), patch("time.time", return_value=20):
                with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                    self.upload("--apply", MID)
            with patch("os.getppid", return_value=123), patch("time.time", return_value=610):
                with self.assertRaisesRegex(ValueError, "Preview this operation first"):
                    self.upload("--apply", MID)
        self.client.fetch.assert_not_called()

    def test_changed_content_or_destination_aborts_before_mkdir(self):
        self.client.html.return_value = listing()
        self.upload()
        self.local.write_bytes(b"HELLO")
        with self.assertRaisesRegex(ValueError, "Preview again"):
            self.upload("--apply", MID)
        self.local.write_bytes(self.data)
        self.remote = "demo/other.txt"
        with self.assertRaisesRegex(ValueError, "Preview this operation first") as caught:
            self.upload("--apply", MID)
        self.assertEqual(caught.exception.details["error_code"], "PREVIEW_REQUIRED")
        self.client.fetch.assert_not_called()

    def test_conflict_after_preview_is_not_an_unknown_submission(self):
        self.remote = "test.txt"
        self.client.html.side_effect = [listing(), listing(), listing(files=[self.remote])]
        self.upload()
        with self.assertRaises(ValueError) as caught:
            self.upload("--apply", MID)
        self.assertEqual(caught.exception.details["error_code"], "DESTINATION_CHANGED")
        self.assertFalse(caught.exception.details["uploaded"])
        self.client.fetch.assert_not_called()

    def test_repeated_apply_never_replaces_the_account(self):
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            cli(command, "delete", self.remote, "--apply", MID, "--apply", "f" * 24)
        command.Session.assert_not_called()

    def test_preview_without_directory_plan_requires_a_new_preview(self):
        self.client.html.return_value = listing()
        save = command.previews.Preview.save

        def old_preview(slot, plan):
            save(slot, {key: value for key, value in plan.items() if key != "new_directories"})

        with patch.object(command.previews.Preview, "save", old_preview):
            self.upload()
        with self.assertRaises(ValueError) as stopped:
            self.upload("--apply", MID)
        self.assertEqual(stopped.exception.details["error_code"], "PREVIEW_MISMATCH")
        self.client.fetch.assert_not_called()

    def test_upload_cannot_recreate_a_disappeared_parent(self):
        self.client.html.side_effect = [listing(folders=["demo"]), listing("demo"), listing(), listing(), listing("demo")]
        self.assertEqual(self.upload()["new_directories"], [])
        self.client.fetch.side_effect = [SUCCESS, SUCCESS, (self.data, {})]
        with self.assertRaises(ValueError) as stopped:
            self.upload("--apply", MID)
        self.assertEqual(stopped.exception.details["error_code"], "PREVIEW_MISMATCH")
        self.client.fetch.assert_not_called()

    def test_two_previews_may_share_a_parent_created_by_the_first_upload(self):
        second = ("upload", self.local, "demo/config.txt")
        self.client.html.return_value = listing()
        self.assertEqual(self.upload()["new_directories"], ["demo"])
        self.assertEqual(self.invoke(*second)["new_directories"], ["demo"])
        folder = listing("demo", files=["test.txt"])
        self.client.html.side_effect = [listing(), listing(), listing("demo"),
                                       listing(folders=["demo"]), folder, folder]
        self.client.fetch.side_effect = [SUCCESS, SUCCESS, (self.data, {}), SUCCESS, (self.data, {})]
        self.assertTrue(self.upload("--apply", MID)["verified"])
        saved = self.invoke(*second, "--apply", MID)
        self.assertTrue(saved["verified"])
        self.assertEqual(saved["new_directories"], [])
        writes = [c.args[0] for c in self.client.fetch.call_args_list if "data" in c.kwargs]
        self.assertEqual(writes, ["/userfile/newfolder", "/userfile/uploadfile", "/userfile/uploadfile"])

    def test_standalone_round_trip(self):
        self.client.html.return_value = listing()
        plan = self.upload()
        self.assertTrue(plan["dry_run"])
        self.assertFalse(plan["verified"])
        self.assertEqual(plan["new_directories"], ["demo"])
        self.assertEqual(plan["bytes_required"], len(self.data))
        self.client.fetch.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.local])

        exists = listing("demo", files=["test.txt"])
        self.client.html.side_effect = [listing(), listing(), listing("demo"), exists, exists]
        self.client.fetch.side_effect = [SUCCESS, SUCCESS] + [(self.data, {})] * 3
        uploaded = self.upload("--apply", MID)
        self.assertTrue(uploaded["verified"] and uploaded["uploaded"])
        self.assertFalse(plan["uploaded"] or plan["reused"] or uploaded["reused"])
        mkdir, send, read = self.client.fetch.call_args_list
        self.assertEqual(mkdir.args, ("/userfile/newfolder",))
        self.assertEqual(parse_qs(mkdir.kwargs["data"], keep_blank_values=True), {b"path": [b""], b"name": [b"demo"]})
        self.assertEqual(send.args, ("/userfile/uploadfile",))
        self.assertIn(b'filename="test.txt"', send.kwargs["data"])
        self.assertIn(self.data, send.kwargs["data"])
        self.assertEqual(read.args, ("/userfiles/demo/test.txt",))
        previous = os.umask(0)
        try:
            downloaded = self.invoke("download", self.remote, self.out)
        finally:
            os.umask(previous)
        if os.name == "posix":
            self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        verified = self.invoke("verify", self.local, self.remote)
        self.assertTrue(verified["verified"])
        for result in (plan, uploaded, downloaded, verified):
            self.assertEqual(result["sha256"], hashlib.sha256(self.data).hexdigest())
            self.assertEqual(result["account_id"], MID)
            self.assertEqual(result["remote"], self.remote)
            self.assertNotIn("author_id", result)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertEqual(set(self.root.iterdir()), {self.out, self.local})
        self.client.require.assert_called_once_with(MID)
        self.assertEqual(self.client.identity.call_count, 3)

    def test_all_operations_pin_account_before_access(self):
        self.client.require.side_effect = self.client.identity.side_effect = ValueError("wrong account")
        for args in (("usage",), ("list",), ("mkdir", "demo", "--apply", MID),
                     ("download", self.remote, self.out),
                     ("verify", self.local, self.remote),
                     ("upload", self.local, self.remote, "--apply", MID),
                     ("delete", "file", "--apply", MID),
                     ("copy", "file", "b", "--apply", MID),
                     ("move", "file", "b", "--apply", MID),
                     ("rename", "file", "b", "--apply", MID)):
            with self.subTest(action=args[0]), self.assertRaisesRegex(ValueError, "wrong account"):
                self.invoke(*args)
        self.client.html.assert_not_called()
        self.client.fetch.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_usage_list_and_directory_creation(self):
        self.client.html.return_value = listing(folders=["demo"], available=47)
        usage = self.invoke("usage")
        self.assertNotIn("entries", usage)
        self.assertEqual(usage["available_bytes"], 47)
        root = self.invoke("list")
        self.assertEqual(root["entries"], {"demo": "folder"})
        for result in (usage, root):
            self.assertEqual(result["remote"], "")
            self.assertEqual(result["account_id"], MID)
            self.assertNotIn("path", result)
            self.assertNotIn("author_id", result)
        self.client.html.side_effect = [listing(folders=["demo"]), listing("demo")] * 3
        self.assertEqual(self.invoke("mkdir", "demo/new")["new_directories"], ["demo/new"])
        self.invoke("mkdir", "demo")
        self.assertEqual(self.invoke("mkdir", "demo", "--apply", MID)["new_directories"], [])
        self.client.fetch.assert_not_called()
        self.client.html.side_effect = [listing()] * 4 + [listing("demo"), listing("demo/new")]
        with self.assertRaisesRegex(ValueError, "previous preview is invalid"):
            self.invoke("mkdir", "demo/new")
        self.invoke("mkdir", "demo/new")
        self.client.fetch.return_value = SUCCESS
        result = self.invoke("mkdir", "demo/new", "--apply", MID)
        self.assertEqual(result["new_directories"], ["demo", "demo/new"])
        self.assertEqual(self.client.fetch.call_count, 2)
        self.assertEqual(self.client.fetch.call_args.kwargs["data"], b"path=%2Fdemo&name=new")
        self.assertEqual(self.client.html.call_args, call("/userfiles/demo/new"))

    def test_root_binary_and_encoded_names(self):
        self.remote = "测试 file.bin"
        raw = b"\xff\x00\n"
        self.local.write_bytes(raw)
        self.client.html.return_value = listing()
        self.client.fetch.side_effect = [SUCCESS, (raw, {})]
        self.assertTrue(self.execute_upload()["verified"])
        write, read = self.client.fetch.call_args_list
        self.assertIn(b'name="path"\r\n\r\n\r\n', write.kwargs["data"])
        self.assertIn(self.remote.encode(), write.kwargs["data"])
        self.assertIn(raw, write.kwargs["data"])
        self.assertEqual(read.args[0], "/userfiles/" + quote(self.remote))

    def test_conflicts_quota_and_new_destination_race_do_not_write(self):
        for pages in ([listing(available=1)], [listing(files=["demo"])],
                      [listing(folders=["demo"]), listing("demo", folders=["test.txt"])],
                      [listing(), listing(folders=["demo"])],
                      [listing(folders=["demo"]), listing("demo"), listing("demo", files=["test.txt"])]):
            self.client.html.return_value = listing()
            self.client.html.side_effect = None
            self.upload()
            self.client.html.side_effect = pages
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.upload("--apply", MID)
        self.client.fetch.assert_not_called()

    def test_identical_file_is_reused_and_different_content_never_overwrites(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing(files=[self.remote], available=0)
        self.client.fetch.side_effect = [(self.data, {}), (self.data, {}), (b"other", {}), (b"other", {})]
        result = self.execute_upload(reuse=True)
        self.assertTrue(result["reused"] and result["verified"])
        self.assertEqual(result["bytes_required"], 0)
        with self.assertRaises(ValueError):
            self.execute_upload(reuse=True)
        with self.assertRaises(ValueError):
            self.invoke("verify", self.local, self.remote)
        self.assertTrue(all("data" not in c.kwargs for c in self.client.fetch.call_args_list))

    def test_upload_checks_readback_and_does_not_retry_ambiguous_writes(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing()
        self.client.fetch.side_effect = [SUCCESS, (b"other", {}), Uncertain()]
        with self.assertRaisesRegex(ValueError, "verification is unconfirmed"):
            self.execute_upload()
        with self.assertRaises(Uncertain):
            self.execute_upload()
        self.assertEqual(self.client.fetch.call_count, 2)

    def test_unsafe_local_state_stops_before_upload(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing()
        with patch.object(command.writes, "save_pending", side_effect=OSError("private")), self.assertRaises(ValueError) as e:
            self.execute_upload()
        self.assertEqual(e.exception.details["error_code"], "LOCAL_IO")
        self.assertNotIn("private", str(e.exception))
        self.client.fetch.assert_not_called()

    def test_unrecognized_record_cannot_be_cleared_by_a_matching_file(self):
        folder = command.storage_state.session.location().parent.resolve() / "storage" / MID
        folder.mkdir(parents=True)
        path = folder / "file.json"
        plan = dict(action="upload", account_id=MID, remote=self.remote, bytes=len(self.data),
                    sha256=hashlib.sha256(self.data).hexdigest())
        command.writes.persist(path, dict(pending=True, plan=plan))
        original = path.read_bytes()
        with self.assertRaises(Uncertain) as error:
            self.invoke("verify", self.local, self.remote)
        self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
        self.assertEqual(path.read_bytes(), original)
        self.client.fetch.assert_not_called()

    def test_malformed_upload_cannot_authorize_a_delete(self):
        state = command.storage_state
        folder = state.session.location().parent.resolve() / "storage" / MID
        folder.mkdir(parents=True)
        for change in (dict(bytes=-1), dict(sha256="bad"), dict(remote="../test.txt"), dict(remote="renamed"),
                       dict(extra="private-marker")):
            plan = dict(action="upload", account_id=MID, remote=self.remote, bytes=1, sha256="a" * 64)
            plan.update(change)
            key = self.remote if change.get("remote") == "renamed" else plan["remote"]
            path = folder / (state.upload_key(key) + ".json")
            command.writes.save_pending(path, plan)
            original = path.read_bytes()
            for args in (("usage",), ("verify", self.local, self.remote), ("delete", self.remote, "--apply", MID)):
                with self.subTest(change=change, args=args), self.assertRaises(Uncertain) as error:
                    self.invoke(*args)
                self.assertEqual(error.exception.details["error_code"], "INVALID_PENDING")
                self.assertNotIn("private-marker", str(error.exception.details))
                self.assertEqual(path.read_bytes(), original)
            path.unlink()
        self.client.fetch.assert_not_called()

    def test_interrupted_upload_blocks_overlapping_writes_until_verified(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing()
        self.client.fetch.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.execute_upload()
        pending, = self.invoke("usage")["pending_uploads"]
        self.assertEqual(pending["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertNotIn(str(self.local), str(pending))
        for command in (("delete", self.remote), ("move", "a", self.remote), ("upload", self.local, self.remote)):
            with self.assertRaises(Uncertain):
                self.invoke(*command, "--apply", MID)
        self.client.fetch.assert_called_once()
        self.client.html.return_value = listing(files=[self.remote])
        self.client.fetch.side_effect = [(b"other", {}), (self.data, {})]
        self.local.write_bytes(b"other")
        with self.assertRaises(Uncertain):
            self.invoke("verify", self.local, self.remote)
        self.local.write_bytes(self.data)
        self.assertTrue(self.invoke("verify", self.local, self.remote)["reconciled"])
        self.assertEqual(self.invoke("usage")["pending_uploads"], [])

    def test_two_simultaneous_uploads_share_a_lock(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing()
        def upload(*args):
            with self.assertRaisesRegex(ValueError, "Another process"):
                self.execute_upload()
        with patch.object(storage, "send_file", side_effect=upload) as send:
            self.client.fetch.return_value = (self.data, {})
            self.assertTrue(self.execute_upload()["verified"])
            send.assert_called_once()

    def test_receipt_distinguishes_reuse_preview_and_lost_response(self):
        self.remote = "test.txt"
        self.client.html.return_value = listing(files=[self.remote])
        self.client.fetch.return_value = (self.data, {})
        for args in ((), ("--apply", MID)):
            result = self.upload(*args)
            self.assertTrue(result["reused"] and result["verified"])
            self.assertFalse(result["uploaded"])
            self.assertEqual(result["dry_run"], not args)
            self.assertEqual(result["account_id"], MID)
            self.assertNotIn("author_id", result)
            self.assertEqual(result["verification"], "remote_sha256")
        self.client.html.return_value = listing()
        self.client.fetch.side_effect = Uncertain("timeout")
        with self.assertRaises(Uncertain) as failure:
            self.execute_upload()
        details = failure.exception.details
        self.assertIsNone(details["uploaded"])
        self.assertEqual(details["account_id"], MID)
        self.assertNotIn("author_id", details)
        self.assertFalse(details["verified"])
        self.assertEqual(details["sha256"], result["sha256"])
        self.assertEqual(details["next_command"], ["storage.py", "verify", str(self.local), self.remote])
        self.assertEqual(sum("data" in c.kwargs for c in self.client.fetch.call_args_list), 1)

    def test_download_requires_file_and_preserves_destination(self):
        self.client.html.return_value = listing("demo", folders=["test.txt"])
        with self.assertRaises(ValueError):
            self.invoke("download", self.remote, self.out)
        self.client.fetch.assert_not_called()
        self.client.html.return_value = listing("demo", files=["test.txt"])
        for headers in ({"Content-Type": "text/html"}, {"Content-Length": "40"}):
            self.client.fetch.return_value = (b"error", headers)
            with self.assertRaises(ValueError):
                self.invoke("download", self.remote, self.out)
            self.assertFalse(self.out.exists())
        with self.assertRaises(ValueError):
            self.invoke("download", self.remote, self.local)
        self.assertEqual(self.local.read_bytes(), self.data)

    def test_paths_and_explicit_write_flag(self):
        for bad in ("", ".", "..", "/a", "a/", "a//b", "a/../b", "a\\b", "%2e", "C:/x", "a?b", "a#b",
                    'a"b', "a\nb"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                storage.remote_path(bad)
        for name in ('bad"name', "bad\r\nname", "a/b", "a\\b"):
            with self.assertRaises(ValueError):
                forms.multipart({}, "file", name, b"data")
        with self.assertRaises(ValueError):
            forms.multipart({}, "source", "new name.rs", b"source")
        for options in (("--app", MID), ("--apply",), ("--apply", "not-an-id"), ("--author-id", MID)):
            with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                self.upload(*options)
        self.client.identity.assert_not_called()
        self.client.require.assert_not_called()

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

    def test_each_nonempty_chunk_response_must_succeed(self):
        for raw in (b'<pre>{"success":false}</pre>', b'\xef\xbb\xbf{"success":false}', b"<html>bad</html>"):
            self.client.fetch.reset_mock()
            self.client.fetch.return_value = (raw, {})
            with patch.object(storage, "CHUNK", 4), self.assertRaises(ValueError):
                storage.send_file(self.client, "demo", "file.bin", b"123456789")
            self.client.fetch.assert_called_once()

    def test_chunk_protocol(self):
        self.client.fetch.side_effect = [(b"", {}), SUCCESS]
        with patch.object(storage, "CHUNK", 4):
            storage.send_file(self.client, "amazons/demo", "model.bin", b"123456789")
        first, last = self.client.fetch.call_args_list
        self.assertIn(b'1234\r\n', first.kwargs["data"])
        self.assertIn(b'56789\r\n', last.kwargs["data"])
        self.assertIn(b'name="resumableChunkNumber"\r\n\r\n2', last.kwargs["data"])
        self.assertIn(b'name="path"\r\n\r\n/amazons/demo', last.kwargs["data"])
