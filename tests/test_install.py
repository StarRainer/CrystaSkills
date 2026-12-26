"""Exercise installation and replacement in isolated temporary projects."""

import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install import install


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.agents = self.project / ".agents"
        self.target = self.agents / "skills/botzone"
        self.entry = self.target / "SKILL.md"
        install(self.project, False)

    def test_missing_project_has_an_english_error_and_preserves_the_path(self):
        script = Path(__file__).resolve().parents[1] / "install.py"
        missing = self.project / "missing"
        result = subprocess.run([sys.executable, "-X", "utf8", str(script), "--project", str(missing)],
                                capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn("File or directory not found", result.stderr)
        self.assertIn(missing.name, result.stderr)

    def test_backup_message_survives_a_limited_console_encoding(self):
        script = Path(__file__).resolve().parents[1] / "install.py"
        project = self.project / "棋局"
        project.mkdir()
        install(project, False)
        (project / ".agents/skills/botzone/SKILL.md").write_bytes(b"local edit")
        result = subprocess.run([sys.executable, str(script), "--project", str(project), "--update"],
                                capture_output=True, timeout=15, env=dict(os.environ, PYTHONIOENCODING="ascii"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"Backing up", result.stdout)
        backup, = (project / ".agents/backups").glob("bz-*/botzone")
        self.assertEqual((backup / "SKILL.md").read_bytes(), b"local edit")

    def test_repeat_is_a_noop_even_with_bytecode(self):
        cache = self.target / "scripts/__pycache__"
        cache.mkdir()
        (cache / "bot.pyc").write_bytes(b"cache")
        installed = self.entry.stat().st_mtime_ns
        for update in (False, True):
            install(self.project, update)
            self.assertEqual(self.entry.stat().st_mtime_ns, installed)
        self.assertFalse((self.agents / "backups").exists())

    def test_replacement_preserves_original_tree_and_leaves_other_skills_alone(self):
        original = self.entry.read_bytes()
        other = self.target.parent / "botzone-custom/SKILL.md"
        other.parent.mkdir()
        other.write_bytes(b"unrelated")
        self.entry.write_bytes(b"local edit")
        extra = self.target / "scripts/custom.py"
        extra.write_bytes(b"local script")
        with self.assertRaisesRegex(ValueError, "--update"):
            install(self.project, False)
        self.assertEqual(self.entry.read_bytes(), b"local edit")
        install(self.project, True)
        backup, = (self.agents / "backups").glob("bz-*/botzone")
        self.assertEqual((backup / "SKILL.md").read_bytes(), b"local edit")
        self.assertEqual((backup / "scripts/custom.py").read_bytes(), b"local script")
        self.assertEqual(self.entry.read_bytes(), original)
        self.assertFalse(extra.exists())
        self.assertEqual(other.read_bytes(), b"unrelated")

    def test_ignores_finder_metadata_but_detects_case_only_renames(self):
        extra = self.target / "references/.DS_Store"
        extra.write_bytes(b"local metadata")
        install(self.project, False)
        self.assertEqual(extra.read_bytes(), b"local metadata")
        script = self.target / "scripts/auth.py"
        script.rename(script.with_name("swap")).rename(script.with_name("Auth.py"))
        with self.assertRaisesRegex(ValueError, "--update"):
            install(self.project, False)

    def test_unreadable_package_never_replaces_an_install(self):
        with patch.object(Path, "iterdir", side_effect=PermissionError), self.assertRaises(PermissionError):
            install(self.project, True)
        self.assertTrue(self.entry.is_file())
        self.assertFalse((self.agents / "backups").exists())

    def test_managed_directory_must_not_be_a_link(self):
        other = self.project / "备用 副本"
        self.target.rename(other)
        if os.name == "nt":
            # A junction does not require developer mode or elevated symlink permissions.
            import _winapi
            _winapi.CreateJunction(str(other), str(self.target))
        else:
            self.target.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "linked path"):
            install(self.project, True)
        self.assertTrue((other / "SKILL.md").is_file())

    def test_failed_staging_never_touches_the_install(self):
        self.entry.write_bytes(b"original")
        with patch.object(Path, "write_bytes", side_effect=PermissionError), self.assertRaises(PermissionError):
            install(self.project, True)
        self.assertEqual(self.entry.read_bytes(), b"original")
        self.assertFalse((self.agents / "backups").exists())

    def test_interrupt_after_backup_restores_every_file(self):
        self.entry.write_bytes(b"original")
        rename = Path.rename

        def interrupted(path, dst):
            result = rename(path, dst)
            if path == self.target:
                raise KeyboardInterrupt()
            return result

        before = {f: f.read_bytes() for f in self.target.rglob("*") if f.is_file()}
        with patch.object(Path, "rename", interrupted), self.assertRaises(KeyboardInterrupt):
            install(self.project, True)
        self.assertEqual({f: f.read_bytes() for f in self.target.rglob("*") if f.is_file()}, before)
        install(self.project, True)
        self.assertNotEqual(self.entry.read_bytes(), b"original")

    def test_locked_restore_leaves_a_recoverable_copy(self):
        self.entry.write_bytes(b"original")
        rename = Path.rename

        def locked(path, dst):
            if dst == self.target:
                raise PermissionError("locked")
            return rename(path, dst)

        with patch.object(Path, "rename", locked), patch("sys.stdout", io.StringIO()) as out, \
                self.assertRaises(PermissionError):
            install(self.project, True)
        backup, = (self.agents / "backups").glob("bz-*/botzone")
        self.assertIn(str(backup), out.getvalue())
        self.assertEqual((backup / "SKILL.md").read_bytes(), b"original")

    def test_non_directory_target_is_never_replaced(self):
        self.target.rename(self.agents / "original")
        self.target.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            install(self.project, True)
        self.assertEqual(self.target.read_bytes(), b"unrelated")
