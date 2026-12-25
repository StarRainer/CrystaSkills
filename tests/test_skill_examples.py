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
    def examples(self, folder):
        name = folder.name.removeprefix("botzone-")
        module = skill(name)
        examples = []
        for doc in sorted(folder.rglob("*.md")):
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
                if line.startswith("python "):
                    with self.subTest(doc=doc, line=number):
                        tokens = shlex.split(line)
                        self.assertEqual(tokens[:4], [
                            "python", "-X", "utf8", f".agents/skills/{folder.name}/scripts/{name}.py"])
                        argv = [IDS.get(token, token) for token in tokens[3:]]
                        examples.append(parse_example(module, argv))
        return examples

    def test_documented_arguments(self):
        for folder in sorted((ROOT / "skills").glob("botzone-*")):
            with self.subTest(skill=folder.name):
                self.assertTrue(self.examples(folder), "Missing example")

    def test_closed_source_update_example(self):
        commands = self.examples(ROOT / "skills/botzone-deploy")
        updates = [a for a in commands if a.action == "prepare" and a.from_release]
        self.assertTrue(updates)
        for update in updates:
            self.assertEqual(update.visibility, "private")
            self.assertTrue(update.smoke)
            if update.data_version:
                self.assertTrue(update.persistent)
                self.assertTrue(any(a.action == "audit" and a.folder == update.out and a.download_dir
                                    for a in commands))

    def test_previews_and_resume_use_the_same_plan(self):
        preview = checked = None
        for args in self.examples(ROOT / "skills/botzone-localai"):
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
