"""Exercise clean and split Botzone installations without modifying a user project."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install import COMMANDS, install


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.skills = self.project / ".agents" / "skills"
        self.backups = self.skills.parent / "backups"
        self.target = self.skills / "botzone"

    def split(self):
        for name in COMMANDS:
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
        self.assertEqual(len(list(self.skills.rglob("SKILL.md"))), len(COMMANDS))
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
        for name in COMMANDS:
            self.assertTrue((self.skills / ("botzone-" + name) / "SKILL.md").is_file())
        self.assertTrue((self.skills / "_botzone/catalog.py").is_file())
        self.assertFalse((self.target / "SKILL.md").exists())
        install(self.project, True)
        self.assertEqual(list(self.skills.rglob("SKILL.md")), [self.target / "SKILL.md"])
