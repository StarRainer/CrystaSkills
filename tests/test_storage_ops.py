"""Offline account storage with observable writes and concurrent changes."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, quote, unquote

from cli_helpers import BOT, MID, cli, skill
from storage_site import SUCCESS, listing
from _botzone import storage
from _botzone.session import Session, Uncertain

command = skill("storage")


class FileOperations(unittest.TestCase):
    def setUp(self):
        self.items = {"a": None, "a/empty": None, "a/test.txt": b"hello", "b": b"other"}
        self.available = 100
        self.writes = []
        self.client = Mock(spec=Session)
        self.client.identity.return_value = {"account_id": MID}
        self.client.html.side_effect = self.html
        self.client.fetch.side_effect = self.fetch
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        for stub in (patch("_botzone.session.location", return_value=Path(state.name) / "session"),
                     patch.object(command, "Session", return_value=self.client),
                     patch.object(storage, "send_file", side_effect=self.send)):
            stub.start()
            self.addCleanup(stub.stop)

    def html(self, url):
        parent = unquote(url.removeprefix("/userfiles")).lstrip("/")
        if parent:
            self.assertIsNone(self.items[parent])
        children = {path: data for path, data in self.items.items() if path.rpartition("/")[0] == parent}
        files, folders = [], []
        controls = ""
        for path, data in children.items():
            (folders if data is None else files).append(path.rpartition("/")[2])
            controls += f'<button onclick="Delete(this)" data-filename="/{path}"></button>'
        body = listing(parent, files=files, folders=folders, available=self.available)
        return f"<html>{body}{controls}</html>"

    def fetch(self, url, **kwargs):
        if "data" not in kwargs:
            self.assertTrue(url.startswith("/userfiles/"))
            return self.items[unquote(url[len("/userfiles/"):])], {}
        if url == "/userfile/newfolder":
            fields = parse_qs(kwargs["data"].decode(), keep_blank_values=True)
            path = (fields["path"][0] + "/" + fields["name"][0]).lstrip("/")
            self.assertNotIn(path, self.items)
            self.items[path] = None
            self.writes.append(("mkdir", path))
        else:
            self.assertTrue(url.startswith("/userfile/delete/"))
            path = unquote(url[len("/userfile/delete/"):])
            self.assertEqual(kwargs["data"], b"")
            self.assertFalse(any(p.startswith(path + "/") for p in self.items))
            self.writes.append(("delete", path))
            del self.items[path]
        return SUCCESS

    def send(self, client, directory, name, data):
        path = (directory + "/" + name).lstrip("/")
        self.assertNotIn(path, self.items)
        self.items[path] = data
        self.writes.append(("upload", path))

    def apply(self, *args):
        if args[0] != "delete" or len(args) == 2:
            cli(command, *args)
        return cli(command, *args, "--apply", MID)

    def test_previews_list_every_entry_and_do_not_write(self):
        self.assertIn("test.txt", cli(command, "list", "a")["entries"])
        for args in (("copy", "a", "backup"), ("move", "a", "backup"), ("rename", "a", "backup"),
                     ("delete", "a")):
            plan = cli(command, *args)
            self.assertTrue(plan["dry_run"])
            self.assertEqual([entry["path"] for entry in plan["entries"]], ["a", "a/empty", "a/test.txt"])
            self.assertEqual(plan["bytes"], 5)
        self.assertTrue(plan["confirmation"])
        self.assertEqual(self.writes, [])

    def test_file_copy_move_and_rename(self):
        self.apply("copy", "a/test.txt", "copy")
        self.assertEqual(self.items["copy"], self.items["a/test.txt"])
        self.apply("move", "copy", "x/子 目录/data")
        self.assertNotIn("copy", self.items)
        self.apply("rename", "x/子 目录/data", "新 文件.bin")
        self.assertEqual(self.items["x/子 目录/新 文件.bin"], b"hello")
        self.assertNotIn("x/子 目录/data", self.items)
        self.apply("delete", "x/子 目录/新 文件.bin")
        self.assertEqual(self.client.fetch.call_args.args[0], "/userfile/delete/" + quote("x/子 目录/新 文件.bin"))

    def test_directory_moves_preserve_empty_subdirectories(self):
        self.apply("copy", "a", "x/y")
        self.apply("move", "x/y", "t")
        self.apply("rename", "t", "archive")
        self.assertEqual(self.items, {"a": None, "a/empty": None, "a/test.txt": b"hello", "b": b"other",
                                      "x": None, "archive": None, "archive/empty": None, "archive/test.txt": b"hello"})

    def test_recursive_deletion_requires_separate_matching_confirmation(self):
        code = cli(command, "delete", "a")["confirmation"]
        for args in (("a",), ("a", "bad"), ("a/empty", code), ("b", code)):
            with self.assertRaises(ValueError):
                cli(command, "delete", *args, "--apply", MID)
        with self.assertRaises(ValueError):
            cli(command, "delete", "a", code, "--apply", BOT)
        self.items["a/test.txt"] = b"HELLO"
        with self.assertRaises(ValueError):
            self.apply("delete", "a", code)
        self.items["a/test.txt"] = b"hello"
        code = cli(command, "delete", "a")["confirmation"]
        self.items["a/new"] = None
        with self.assertRaises(ValueError):
            self.apply("delete", "a", code)
        self.assertEqual(self.writes, [])
        code = cli(command, "delete", "a")["confirmation"]
        self.assertTrue(self.apply("delete", "a", code)["deleted"])
        self.assertEqual(self.writes[-1], ("delete", "a"))
        self.assertEqual(self.items, {"b": b"other"})

    def test_empty_directory_and_file_can_be_deleted_individually(self):
        self.apply("delete", "a/empty")
        self.apply("delete", "b")
        self.assertEqual(self.items, {"a": None, "a/test.txt": b"hello"})

    def test_overlap_existing_target_missing_source_and_quota(self):
        for args in (("copy", "a", "a/descendant"), ("move", "b", "b"), ("rename", "a/test.txt", "dir/b"),
                     ("move", "b", "a"), ("copy", "a", "b"), ("rename", "a/test.txt", "empty"),
                     ("delete", "missing"), ("move", "a/test.txt", "a")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.apply(*args)
        self.available = 4
        with self.assertRaises(ValueError):
            self.apply("move", "a", "new/path")
        self.assertEqual(self.writes, [])

    def test_corrupt_copy_or_changed_source_never_triggers_deletion(self):
        for changed in ("b", "new"):
            def corrupt(*args):
                self.send(*args)
                self.items[changed] = b"stale"
            self.items = {"b": b"other"}
            with patch.object(storage, "send_file", side_effect=corrupt), self.assertRaises(ValueError):
                self.apply("move", "b", "new")
            self.assertEqual(set(self.items), {"b", "new"})
        self.assertFalse(any(op == "delete" for op, _ in self.writes))

    def test_interrupted_copy_leaves_source_intact(self):
        before = self.items.copy()
        with patch.object(storage, "send_file", side_effect=Uncertain()), self.assertRaises(Uncertain):
            self.apply("move", "a", "new")
        for name, data in before.items():
            self.assertEqual(self.items[name], data)
        self.assertFalse(any(op == "delete" for op, _ in self.writes))

    def test_recheck_before_deleting_folder_and_after_delete(self):
        late = listing("a/empty", files=["late"]) + '<button onclick="Delete(this)" data-filename="/a/empty/late"></button>'
        cli(command, "delete", "a/empty")
        self.client.html.side_effect = [self.html("/userfiles/a"), self.html("/userfiles/a/empty"),
                                        self.html("/userfiles/a"), f"<html>{late}</html>"]
        with self.assertRaisesRegex(ValueError, "still contains items"):
            cli(command, "delete", "a/empty", "--apply", MID)
        self.assertEqual(self.writes, [])
        self.client.html.side_effect = self.html
        with patch.object(command.storage_ops, "post") as post, self.assertRaisesRegex(ValueError, "Could not confirm deletion"):
            self.apply("delete", "b")
        post.assert_called_once()

    def test_changed_file_cannot_be_moved_or_deleted_with_an_old_preview(self):
        for args in (("delete", "b"), ("move", "b", "new"), ("rename", "b", "new"), ("copy", "b", "new")):
            self.items["b"] = b"other"
            cli(command, *args)
            self.items["b"] = b"OTHER"
            with self.assertRaisesRegex(ValueError, "Preview again"):
                cli(command, *args, "--apply", MID)
        self.assertEqual(self.writes, [])

    def test_truncated_listing_never_looks_like_an_empty_folder(self):
        self.client.html.side_effect = [self.html("/userfiles"), "<html>" + listing("a")]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.apply("delete", "a")
        self.client.fetch.assert_not_called()

    def test_malformed_controls_and_uncertain_delete_are_not_retried(self):
        self.client.html.side_effect = lambda path: self.html(path).replace('data-filename="/b"', 'data-filename="/c"')
        with self.assertRaises(ValueError):
            self.apply("delete", "b")
        self.client.fetch.assert_not_called()
        self.client.html.side_effect = self.html
        with patch.object(command.storage_ops, "post", side_effect=Uncertain()) as post, self.assertRaises(Uncertain):
            self.apply("delete", "b")
        post.assert_called_once()
