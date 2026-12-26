"""End-to-end black-box checks using fresh installs and a new process for every CLI call."""

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bot_site import BOT, GAME, OLD, OWNER, SOURCE, VERSION


class Replacement(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runner = Path(__file__).with_name("offline_botzone.py").resolve()
        (self.root / ".offline").mkdir()
        self.python = [sys.executable, "-B", "-X", "utf8"]
        subprocess.run([*self.python, self.runner.parents[1] / "install.py", "--project", self.root],
                       cwd=self.root, check=True, capture_output=True, timeout=20)
        (self.root / "player.rs").write_bytes(SOURCE)

    def invoke(self, script, *args, failure=False):
        command = [*self.python, self.runner, f".agents/skills/botzone/scripts/{script}.py", *args]
        proc = subprocess.run(command, cwd=self.root, capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(proc.returncode, int(failure), (script, args, proc.stderr))
        self.assertNotIn("offline=demo", proc.stdout + proc.stderr)
        self.assertNotIn("fn main", proc.stdout + proc.stderr)
        self.assertNotIn("preview_id", proc.stdout + proc.stderr)
        return json.loads(proc.stderr if failure else proc.stdout)

    def test_another_process_cannot_send_a_file_while_account_storage_is_locked(self):
        from cli_helpers import skill
        storage = skill("storage")
        cmd = ("storage", "upload", "player.rs", "demo.rs")
        plan = self.invoke(*cmd)
        self.assertNotIn("preview_id", plan)
        folder = self.root / ".offline" / "storage" / OWNER
        with storage.writes.exclusive(folder):
            failed = self.invoke(*cmd, "--apply", OWNER, failure=True)
            self.assertIn("Another process", failed["message"])
        fixture = json.loads((self.root / ".offline/fixture.json").read_text(encoding="utf8"))
        self.assertEqual(fixture["posts"], [])
        self.assertTrue(self.invoke(*cmd, "--apply", OWNER)["verified"])
        usage = self.invoke("storage", "usage")
        self.assertEqual(usage["used"], len(SOURCE))
        self.assertEqual(usage["pending_uploads"], [])

    def test_installed_cli_separates_windows_and_consumes_a_write_once(self):
        cmd = ("storage", "upload", "player.rs", "demo.rs")
        apply = (*cmd, "--apply", OWNER)
        with patch.dict("os.environ", WT_SESSION="window-a"):
            original = self.invoke(*cmd)
        with patch.dict("os.environ", WT_SESSION="window-b"):
            self.assertEqual(self.invoke(*apply, failure=True)["error_code"], "PREVIEW_REQUIRED")
            (self.root / "player.rs").write_bytes(b"replacement")
            self.assertNotEqual(self.invoke(*cmd)["sha256"], original["sha256"])
        (self.root / "player.rs").write_bytes(SOURCE)
        with patch.dict("os.environ", WT_SESSION="window-a"):
            saved = self.invoke(*apply)
            self.assertTrue(saved["uploaded"] and saved["verified"])
            self.assertEqual(saved["sha256"], original["sha256"])
        with patch.dict("os.environ", WT_SESSION="window-b"):
            self.assertEqual(self.invoke(*apply, failure=True)["error_code"], "PREVIEW_REQUIRED")
        fixture = json.loads((self.root / ".offline/fixture.json").read_text(encoding="utf8"))
        self.assertEqual(len(fixture["posts"]), 1)

    def test_recursive_confirmation_never_crosses_tasks(self):
        upload = ("storage", "upload", "player.rs", "demo/test.rs")
        self.invoke(*upload)
        self.assertTrue(self.invoke(*upload, "--apply", OWNER)["uploaded"])
        delete = ("storage", "delete", "demo")
        code = self.invoke(*delete)["confirmation"]
        with patch.dict("os.environ", CODEX_THREAD_ID="other-task"):
            other = self.invoke(*delete)["confirmation"]
            self.assertNotEqual(code, other)
            result = self.invoke(*delete, code, "--apply", OWNER, failure=True)
            self.assertEqual(result["error_code"], "CONFIRMATION_REQUIRED")
        self.assertTrue(self.invoke(*delete, code, "--apply", OWNER)["deleted"])
        self.assertEqual(self.invoke("storage", "list")["entries"], {})
        fixture = json.loads((self.root / ".offline/fixture.json").read_text(encoding="utf8"))
        self.assertEqual([p for p, _ in fixture["posts"] if p.startswith("/userfile/delete/")],
                         ["/userfile/delete/demo/test.rs", "/userfile/delete/demo"])

    def test_replace_private_bot_using_only_installed_commands(self):
        call = self.invoke
        self.assertEqual(call("auth", "whoami")["account_id"], OWNER)
        self.assertFalse(call("bot", "pending")["operations"])
        self.assertEqual(call("bot", "list", "--game", "Ataxx", "--name", "Demo")["bots"][0]["bot_id"], OLD)
        versions = call("bot", "versions", OLD)["versions"]
        self.assertEqual(len(versions), 11)
        self.assertTrue(call("ladder", "status", OLD)["latest_on_ladder"])
        files = call("bot", "export", OLD, "backups", "all", "--private")["files"]
        self.assertEqual([v["version_id"] for v in files], [v["version_id"] for v in versions])
        if os.name == "posix":
            directory = self.root / "backups" / OLD
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            for path in directory.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for file in files:
            data = Path(file["path"]).read_bytes()
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (file["bytes"], file["sha256"]))
        spec = ("Ataxx", "Demo", "rs", "simple", "player.rs", "--persistent")
        check = call("bot", "check", *spec)
        self.assertTrue(check["only_name_conflict"])
        self.assertEqual(check["conflicts"], [OLD])
        for name in ("model.bin", "config.json"):
            data = b"fixture " + name.encode()
            (self.root / name).write_bytes(data)
            cmd = ("storage", "upload", name, "models/v2/" + name)
            before = call(*cmd)
            self.assertTrue(before["dry_run"])
            result = call(*cmd, "--apply", OWNER)
            self.assertTrue(result["uploaded"] and result["verified"])
            self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        delete = call("bot", "delete", OLD)
        self.assertEqual(delete["version_count"], 11)
        self.assertEqual(delete["version_ids"], [v["version_id"] for v in files])
        self.assertTrue(call("bot", "delete", OLD, delete["confirmation"], "--apply", OWNER)["deleted"])
        self.assertTrue(call("bot", "check", *spec)["ready_to_create"])
        preview = call("bot", "create", *spec)
        self.assertNotIn("preview_id", preview)
        partial = call("bot", "create", *spec, "--apply", OWNER, failure=True)
        self.assertEqual((partial["status"], partial["repairable"]), ("partial", True))
        self.assertEqual(call("ladder", "join", BOT, failure=True)["error_code"], "PENDING_OPERATION")
        op = call("bot", "pending")["operations"][0]["operation_id"]
        repair = call("bot", "repair", op)
        self.assertFalse(repair["after"]["open_source"])
        self.assertEqual((repair["game"], repair["game_id"], repair["name"]), ("Ataxx", GAME, "Demo"))
        lost = call("bot", "repair", op, "--apply", OWNER, failure=True)
        self.assertEqual(lost["error_code"], "WRITE_UNKNOWN")
        receipt = call("bot", "repair", op, "--reconcile")
        self.assertEqual(receipt["repair_status"], "verified")
        self.assertTrue(receipt["source_verified"] and receipt["settings_verified"])
        info = call("bot", "info", receipt["bot_id"])
        self.assertTrue(info["persistent"] and info["simple_io"])
        self.assertFalse(info["open_source"])
        self.assertEqual(receipt["version_id"], VERSION)
        join = call("ladder", "join", BOT)
        self.assertEqual((receipt["account_id"], receipt["bot_id"], receipt["game_id"]), (OWNER, BOT, GAME))
        for key in ("account_id", "bot_id", "game_id", "version_id"):
            self.assertEqual(join[key], receipt[key])
        self.assertEqual(receipt["settings"], dict(simple_io=True, persistent=True, open_source=False))
        for key, value in receipt["settings"].items():
            self.assertEqual(join[key], value)
        lost = call("ladder", "join", BOT, "--apply", OWNER, "--accept-score-reset", failure=True)
        self.assertEqual(lost["next_command"], ["ladder.py", "join", BOT, "--reconcile"])
        self.assertTrue(call("ladder", "join", BOT, "--reconcile")["latest_on_ladder"])
        calls = json.loads((self.root / ".offline/fixture.json").read_text(encoding="utf8"))["calls"]
        self.assertEqual(calls[-4][0], "POST")
        self.assertEqual(calls[-3], ["GET", "/mybots"])
        self.assertEqual(calls[-2], ["GET", "/mybots/detail/" + BOT])
        self.assertTrue(calls[-1][1].startswith("/game/ranklist/"))
        result = call("ladder", "status", BOT)
        self.assertEqual(result["author_id"], receipt["account_id"])
        for key in ("bot_id", "game_id", "version_id"):
            self.assertEqual(result[key], receipt[key])
        self.assertEqual(result["ranked_version_id"], receipt["version_id"])
        self.assertFalse(call("bot", "pending")["operations"])
        fixture = json.loads((self.root / ".offline/fixture.json").read_text(encoding="utf8"))
        self.assertEqual([p for p, _ in fixture["posts"]], ["/userfile/newfolder"] * 2 +
                         ["/userfile/uploadfile"] * 2 + ["/mybots/delete", "/mybots/create",
                                                         "/mybots/modify", "/mybots/rankbot"])
        self.assertFalse(any("opensource" in fields for _, fields in fixture["posts"]))
