"""Parse documented commands offline, stopping before any command handler."""

import argparse
import os
import shlex
import sys
import unittest
from unittest.mock import patch

from test_botzone import ROOT, skill

IDS = {key: f"{i:024x}" for i, key in enumerate(
    ("ACCOUNT_ID", "BOT_ID", "VERSION_ID", "NEW_VERSION_ID", "MATCH_ID", "MATCH_ID_2"), 1)}
PARSE = argparse.ArgumentParser.parse_args


class Parsed(Exception):
    """Return the namespace without executing the selected action."""


def parse_example(module, argv):
    def capture(parser):
        raise Parsed(PARSE(parser))

    with patch.object(sys, "argv", argv), patch.dict(os.environ, {}, clear=True), \
            patch.object(argparse.ArgumentParser, "parse_args", capture):
        try:
            module.main()
        except Parsed as result:
            return result.args[0]
        raise AssertionError("Command skipped argument parsing")


class SkillExamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = ROOT / "skills/botzone"
        modules = {p.name: skill(p.stem) for p in (folder / "scripts").glob("*.py")}
        cls.commands = {name: [] for name in modules}
        for doc in sorted((folder / "references").glob("*.md")):
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
                if not line.startswith("python "):
                    continue
                tokens = shlex.split(line)
                name = tokens[3].rsplit("/", 1)[-1]
                expected = ["python", "-X", "utf8", f".agents/skills/botzone/scripts/{name}"]
                if tokens[:4] != expected or name not in modules:
                    raise AssertionError(f"Unknown entry point at {doc}:{number}")
                argv = [IDS.get(token, token) for token in tokens[3:]]
                cls.commands[name].append(parse_example(modules[name], argv))

    def test_documented_arguments(self):
        for name, examples in self.commands.items():
            self.assertTrue(examples, f"Missing example for {name}")

    def test_closed_source_update_example(self):
        commands = self.commands["deploy.py"]
        updates = [a for a in commands if a.action == "prepare" and a.from_release]
        self.assertTrue(updates)
        for update in updates:
            self.assertEqual(update.visibility, "private")
            self.assertTrue(update.bundle)
            self.assertTrue(any(a.action == "audit" and a.folder == update.out and a.download_dir
                                for a in commands))

    def test_account_write_examples_only_preview(self):
        cases = [a for a in self.commands["deploy.py"] if (a.action == "publish" and not a.reconcile)
                 or (a.action == "storage" and a.operation == "upload")]
        cases.extend(a for a in self.commands["ladder.py"]
                     if a.action in ("join", "leave", "challenge") and not getattr(a, "check", False))
        self.assertEqual({a.action for a in cases}, {"storage", "publish", "join", "leave", "challenge"})
        examples = self.commands["storage.py"]
        self.assertEqual({a.action for a in examples},
                         {"usage", "list", "mkdir", "upload", "download", "verify", "copy", "move", "rename", "delete"})
        self.assertFalse(any(getattr(a, "apply", None) for a in examples))
        for args in cases:
            self.assertTrue(args.author_id and args.dry_run and not args.apply)
            if args.action in ("join", "leave"):
                self.assertTrue(args.version_id and not args.accept_score_reset)

    def test_previews_and_resume_use_the_same_plan(self):
        preview = checked = None
        for args in self.commands["localai.py"]:
            if args.action == "run":
                self.assertTrue(args.dry_run and args.account)
                preview, checked = args, None
            elif args.action == "status":
                checked = args.out
            elif args.action == "resume":
                self.assertIsNotNone(preview)
                self.assertEqual(args.out, checked)
                self.assertEqual((args.out, args.account, args.engine),
                                 (preview.out, preview.account, preview.engine))
