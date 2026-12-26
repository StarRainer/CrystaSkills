"""Exercise clean and split Botzone installations without modifying a user project."""

import io
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install import LEGACY, RETIRED, install


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.skills = self.project / ".agents" / "skills"
        self.backups = self.skills.parent / "backups"
        self.target = self.skills / "botzone"

    def split(self):
        for name in LEGACY:
            old = self.skills / ("botzone-" + name)
            (old / "scripts").mkdir(parents=True)
            (old / "SKILL.md").write_text(f"---\nname: {old.name}\n---\nLocal notes\n", encoding="utf8")
            (old / "scripts" / (name + ".py")).write_bytes(b"# local changes\n")
        shared = self.skills / "_botzone"
        shared.mkdir()
        for file in ("__init__.py", "catalog.py"):
            (shared / file).touch()
        (self.skills / "botzone-deploy" / "custom.txt").write_bytes(b"preserve")

    def test_migrate_only_known_folders_and_keep_local_edits(self):
        self.split()
        custom = self.skills / "botzone-custom" / "SKILL.md"
        custom.parent.mkdir()
        custom.write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "--update"):
            install(self.project, False)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.backups.exists())
        old = {p.relative_to(self.skills): p.read_bytes() for p in self.skills.rglob("*")
               if p.is_file() and p != custom}
        install(self.project, True)
        backup, = self.backups.iterdir()
        self.assertEqual({p.relative_to(backup): p.read_bytes() for p in backup.rglob("*") if p.is_file()}, old)
        self.assertEqual(set(self.skills.rglob("SKILL.md")), {self.target / "SKILL.md", custom})
        self.assertEqual(custom.read_bytes(), b"unrelated")
        self.assertFalse((self.skills / "_botzone").exists())
        install(self.project, False)
        self.assertEqual(list(self.backups.iterdir()), [backup])

    def test_unrecognized_old_directory_stays_in_place(self):
        old = self.skills / "botzone-ranking" / "SKILL.md"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            install(self.project, True)
        self.assertEqual(old.read_bytes(), b"unrelated")
        self.assertFalse(self.target.exists())

    def test_upgrade_retires_only_known_bot_files_and_keeps_backup(self):
        self.assertTrue({"scripts/ranking.py", "scripts/doctor.py", "scripts/ladder.ps1",
                         "references/ranking.md", "references/doctor.md", "scripts/_botzone/report.py",
                         "scripts/_botzone/series.py", "scripts/_botzone/ladder.py"} <= set(RETIRED))
        for name in (*RETIRED, "references/local-notes.md"):
            path = self.target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"local customizations")
        with self.assertRaisesRegex(ValueError, "--update"):
            install(self.project, False)
        with patch.object(Path, "write_bytes", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                install(self.project, True)
        for name in RETIRED:
            self.assertEqual((self.target / name).read_bytes(), b"local customizations")
        install(self.project, True)
        for name in RETIRED:
            self.assertFalse((self.target / name).exists())
            old, = self.backups.glob("bz-*/botzone/" + name)
            self.assertEqual(old.read_bytes(), b"local customizations")
        self.assertEqual((self.target / "references/local-notes.md").read_bytes(), b"local customizations")
        self.assertTrue((self.target / "scripts/bot.py").is_file())
        install(self.project, False)

    def test_keyboard_interrupt_rolls_back_both_migration_and_new_files(self):
        self.split()
        self.check_late_failure(KeyboardInterrupt())
        self.assertTrue((self.skills / "botzone-deploy/custom.txt").is_file())
        self.assertTrue((self.skills / "_botzone/catalog.py").is_file())

    def test_late_install_failure_restores_shared_modules_and_old_entry_points(self):
        self.check_late_failure(PermissionError("locked"))
        install(self.project, True)
        self.assertTrue((self.target / "scripts/bot.py").is_file())

    def check_late_failure(self, cause):
        old = ("scripts/_botzone/storage.py", "scripts/_botzone/publish.py", "SKILL.md", *RETIRED)
        for name in old:
            path = self.target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        original = Path.write_bytes

        def interrupted(path, data):
            if path == self.target / "SKILL.md":
                raise cause
            return original(path, data)

        with patch.object(Path, "write_bytes", interrupted), self.assertRaises(type(cause)):
            install(self.project, True)
        files = {f.relative_to(self.target).as_posix(): f.read_bytes() for f in self.target.rglob("*") if f.is_file()}
        self.assertEqual(files, {name: name.encode() for name in old})

    def test_locked_rollback_preserves_the_old_file_and_reports_its_location(self):
        install(self.project, False)
        target = self.target / "scripts/bot.py"
        target.write_bytes(b"local changes")
        entry = self.target / "SKILL.md"
        entry.write_bytes(b"old entry")
        replace, write = Path.replace, Path.write_bytes

        def interrupted(path, data):
            write(path, data)
            if path == entry:
                raise KeyboardInterrupt()

        def locked(path, dst):
            if dst == target:
                raise PermissionError("locked")
            return replace(path, dst)

        with patch.object(Path, "write_bytes", interrupted), patch.object(Path, "replace", locked), \
                patch("sys.stderr", io.StringIO()) as output, self.assertRaises(PermissionError):
            install(self.project, True)
        self.assertEqual(entry.read_bytes(), b"old entry")
        backup, = self.skills.parent.glob("bz-recovery-*")
        self.assertIn(str(backup), output.getvalue())
        self.assertEqual((backup / "skills/botzone/scripts/bot.py").read_bytes(), b"local changes")

    def test_upgrade_loads_localai_package_over_old_flat_modules(self):
        scripts = self.target / "scripts"
        shared = scripts / "_botzone"
        shared.mkdir(parents=True)
        for name in ("localai.py", "localai_auth.py"):
            (shared / name).write_text('raise AssertionError("Old module loaded")\n', encoding="utf8")
        (scripts / "localai.py").write_text("# old command\n", encoding="utf8")
        install(self.project, True)
        self.assertTrue((shared / "localai/auth.py").is_file())
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(scripts / "localai.py"),
                                 "key", "--help"], check=True, capture_output=True, timeout=15)
        self.assertIn(b"key check", result.stdout)

    def test_new_install_edits_need_update(self):
        install(self.project, False)
        entry = self.target / "SKILL.md"
        before = entry.read_bytes()
        entry.write_bytes(b"local edit")
        with self.assertRaisesRegex(ValueError, "--update"):
            install(self.project, False)
        self.assertEqual(entry.read_bytes(), b"local edit")
        install(self.project, True)
        self.assertEqual(entry.read_bytes(), before)
        self.assertFalse(self.backups.exists())

    def test_failed_install_restores_old_folders(self):
        self.split()
        with patch.object(Path, "write_bytes", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                install(self.project, True)
        self.assertEqual(len(list(self.skills.rglob("SKILL.md"))), len(LEGACY))
        self.assertFalse((self.target / "SKILL.md").exists())
        self.assertTrue((self.skills / "botzone-deploy/custom.txt").is_file())

    def test_failed_move_restores_old_folders(self):
        self.split()
        original = Path.rename

        def interrupted(src, dst):
            if src == self.skills / "botzone-matches":
                raise PermissionError("locked")
            return original(src, dst)

        with patch.object(Path, "rename", interrupted), self.assertRaises(PermissionError):
            install(self.project, True)
        for name in LEGACY:
            self.assertTrue((self.skills / ("botzone-" + name) / "SKILL.md").is_file())
        self.assertTrue((self.skills / "_botzone/catalog.py").is_file())
        self.assertFalse((self.target / "SKILL.md").exists())
        install(self.project, True)
        self.assertEqual(list(self.skills.rglob("SKILL.md")), [self.target / "SKILL.md"])
