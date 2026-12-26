"""Parse documented commands offline, stopping before any command handler."""

import io
import os
import shlex
import sys
import unittest
from unittest.mock import patch

from cli_helpers import ROOT, skill

IDS = {key: f"{i:024x}" for i, key in enumerate(
    ("ACCOUNT_ID", "BOT_ID", "BOT_ID_2", "BOT_ID_3", "VERSION_ID", "NEW_VERSION_ID", "MATCH_ID", "MATCH_ID_2"), 1)}


def parse_example(module, argv):
    with patch.object(sys, "argv", argv), patch.dict(os.environ, {}, clear=True):
        return module.arguments()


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

    def test_subcommand_help_is_in_english(self):
        for name, examples in self.commands.items():
            module = skill(name.removesuffix(".py"))
            for action in sorted({args.action for args in examples}):
                with self.subTest(name=name, action=action), patch("sys.stdout", io.StringIO()) as output:
                    with self.assertRaises(SystemExit) as done:
                        parse_example(module, [name, action, "--help"])
                    self.assertEqual(done.exception.code, 0)
                    self.assertIn("usage:", output.getvalue())
                    self.assertNotRegex(output.getvalue(), r"[\u3400-\u9fff]")

    def test_invalid_argument_combinations_fail_without_running_a_handler(self):
        for name, args in [("ladder", ["board", "Amazons", "5"]), ("matches", ["list", "game"]),
                           ("localai", ["play", "Demo", "demo.exe", "simple", "me", "me"])]:
            with self.subTest(name=name), patch("sys.stderr", io.StringIO()), patch("sys.stdout", io.StringIO()):
                with self.assertRaises(SystemExit) as bad:
                    parse_example(skill(name), [name + ".py", *args])
                self.assertEqual(bad.exception.code, 2)

    def test_examples_respect_command_constraints_before_network_access(self):
        bot = IDS["BOT_ID"]
        cases = [
            ("bot", ["edit", bot, "persistent", "typo"]),
            ("bot", ["source", bot, "latest", "--private"]),
            ("bot", ["check", "Ataxx", "Demo", "rs"]),
            ("ladder", ["challenge", bot, "highest", "--wait", "120"]),
        ]
        for name, args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                parse_example(skill(name), [name + ".py", *args])

    def test_documented_arguments(self):
        for name, examples in self.commands.items():
            self.assertTrue(examples, f"Missing example for {name}")

    def test_bot_examples_use_single_sources_and_never_apply(self):
        commands = self.commands["bot.py"]
        self.assertEqual({a.action for a in commands},
                         {"create", "publish", "check", "pending", "repair", "edit", "delete", "list", "info",
                          "versions", "source", "diff", "export"})
        self.assertEqual({a.field for a in commands if a.action == "edit"},
                         {"description", "persistent", "protocol", "visibility"})
        for action in ("create", "publish", "edit", "delete"):
            examples = [a for a in commands if a.action == action]
            self.assertEqual({a.reconcile for a in examples}, {False, True})
            self.assertFalse(any(a.apply for a in examples))
        self.assertEqual({a.protocol for a in commands if a.action == "create"}, {"simple", "json"})

    def test_ladder_examples_cover_public_and_private_queries(self):
        examples = self.commands["ladder.py"]
        self.assertEqual({a.action for a in examples},
                         {"board", "status", "opponents", "challenge", "join", "leave", "history"})
        self.assertTrue({(None, None), (1, 100), (26, 40), (30, 30)}
                        <= {(a.start, a.end) for a in examples if a.action == "board"})
        self.assertTrue(all(not hasattr(a, "version_id") for a in examples))
        for action in ("opponents", "challenge"):
            self.assertTrue({"highest", IDS["BOT_ID_2"]} <= {a.choice for a in examples if a.action == action})

    def test_game_guide_covers_catalog_and_game_queries(self):
        examples = self.commands["game.py"]
        self.assertEqual({a.action for a in examples}, {"list", "info", "rules", "judge"})
        self.assertTrue(all(a.game for a in examples if a.action != "list"))
        self.assertTrue({"Mahjong-GB", "Chinese-Standard-Mahjong"} <=
                        {a.game for a in examples if a.action == "rules"})

    def test_personal_profile_examples(self):
        personal = self.commands["profile.py"]
        self.assertEqual({a.account for a in personal if a.action == "info"}, {None, IDS["ACCOUNT_ID"]})
        edits = [a for a in personal if a.action == "edit"]
        self.assertEqual({a.field for a in edits}, {"nickname", "avatar"})
        self.assertFalse(any(a.apply for a in edits))

    def test_match_examples_cover_data_access(self):
        examples = self.commands["matches.py"]
        self.assertEqual({a.action for a in examples}, {"list", "detail", "download"})
        self.assertEqual({a.scope for a in examples if a.action == "list"}, {None, "game", "bot"})
        self.assertTrue(any(a.action == "list" and a.scope == "bot" and a.version == 0 for a in examples))
        self.assertTrue(any(a.action == "list" and a.before for a in examples))
        self.assertEqual({len(a.ids) for a in examples if a.action == "download"}, {1, 2})

    def test_account_write_examples_only_preview(self):
        cases = [a for a in self.commands["ladder.py"]
                 if a.action in ("join", "leave", "challenge")]
        self.assertEqual({a.action for a in cases}, {"join", "leave", "challenge"})
        examples = self.commands["storage.py"]
        self.assertEqual({a.action for a in examples},
                         {"usage", "list", "mkdir", "upload", "download", "verify", "copy", "move", "rename", "delete"})
        self.assertFalse(any(getattr(a, "apply", None) for a in examples))
        for args in cases:
            self.assertFalse(args.apply or getattr(args, "accept_score_reset", False))
            if args.action == "challenge":
                self.assertEqual(args.choice is None, args.reconcile)
        for action in ("join", "leave", "challenge"):
            self.assertEqual({a.reconcile for a in cases if a.action == action}, {True, False})

    def test_single_matches_have_explicit_protocol_and_ordered_seats(self):
        commands = self.commands["localai.py"]
        self.assertEqual({a.action for a in commands}, {"key", "play"})
        self.assertTrue({"status", "check", "clear"} <= {a.target for a in commands if a.action == "key"})
        games = [a for a in commands if a.action == "play"]
        self.assertEqual({a.protocol for a in games}, {"simple", "json"})
        self.assertEqual({len(a.players) for a in games}, {2, 3, 4})
        for args in games:
            self.assertEqual(args.players.count("me"), 1)
            self.assertTrue(args.engine)
