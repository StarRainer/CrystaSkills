"""All write scenarios use in-memory clients, including uncertain outcomes."""

import io
import json
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cli_helpers import BOT, GAME, MID, VER, cli, headers, skill
from _botzone import bot_recovery, forms, ladder_state, publish, session
from _botzone.session import Uncertain

bot_cli = skill("bot")

FORM = f"""<div id="games"></div><form id="frmCreateBot">
<select name="game"><option value="{GAME}" data-enable-simpleio="true">Amazons</option></select>
<select name="extension"><option value="rs">Rust</option></select>
<input name="name"><input name="id"><textarea name="description"></textarea>
<input name="source"><input name="code"><input type="checkbox" name="simpleio" disabled>
<input type="checkbox" name="enable_keep_running"><input type="checkbox" name="opensource"></form>"""
ITEM = f'<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}"><h4>Demo</h4></a>'
CODE = b"fn main() {}\n"
LIVE = dict(bot_id=BOT, game_id=GAME, game="Amazons", author_id=MID, name="Demo", simple_io=True, persistent=False,
            latest_extension="rs", description="Amazons", open_source=False, version_id=VER, version=0, disabled=False)
SUCCESS = json.dumps(dict(success=True, bot={"_id": BOT})).encode()


def listing(live):
    def flag(key):
        return str(live[key]).lower()

    return FORM + f'''<a class="botlistitem" data-gameid="{GAME}" data-botid="{BOT}" data-ext="rs"
            data-opensrc="{flag("open_source")}" data-simpleio="{flag("simple_io")}"
            data-enablekeeprunning="{flag("persistent")}"><h4>Demo</h4>
            <p class="botdesc">{live["description"]}</p>
            <p class="botversion"><span>{live["version"]}</span></p></a>'''


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "my player.rs"
        self.source.write_bytes(CODE)
        self.create = ("create", "Amazons", "Demo", "rs", "simple", self.source)
        self.update = ("publish", BOT, self.source)
        self.apply = ("--apply", MID)
        self.client = Mock(spec=session.Session)
        self.client.html.return_value = FORM
        self.client.identity.return_value = {"account_id": MID}
        self.client.require.return_value = FORM
        self.stub(session, "location", return_value=self.root / "state" / "session")
        self.stub(session, "Session", return_value=self.client)
        self.stub(ladder_state, "temporary_profile", return_value=False)
        self.live = self.stub(publish, "public_bot", return_value=LIVE)
        self.stub(bot_recovery, "public_bot", side_effect=self.live)

    def stub(self, module, name, **kwargs):
        stub = patch.object(module, name, **kwargs)
        self.addCleanup(stub.stop)
        return stub.start()

    def invoke(self, *args):
        result = cli(bot_cli, *args)
        self.assertNotIn("preview_id", result)
        return result

    def test_preview_and_single_file_only(self):
        (self.root / "build.json").write_bytes(b"invalid build manifest")
        plan = self.invoke(*self.create)
        self.assertTrue(plan["dry_run"] and plan["simple_io"])
        self.assertEqual((plan["open_source"], plan["persistent"]), (False, False))
        self.assertEqual((plan["account_id"], plan["expected_version"]), (MID, 0))
        self.assertEqual(plan["bytes"], len(CODE))
        self.assertNotIn("source", plan)
        self.client.fetch.assert_not_called()
        for path in (self.root / "state").rglob("*"):
            if path.is_file():
                self.assertNotIn(b"fn main", path.read_bytes())
        self.assertEqual({p.name for p in self.root.iterdir()}, {self.source.name, "build.json", "state"})

    def test_validate_input_before_login(self):
        for data in (b"", b"\xef\xbb\xbf  ", b"\xff", b"\0", b"x" * (publish.LIMIT + 1)):
            self.source.write_bytes(data)
            with self.assertRaises(ValueError):
                self.invoke(*self.create)
        with self.assertRaises(ValueError):
            self.invoke(*self.create[:-1], self.root)
        session.Session.assert_not_called()

    def test_no_abbreviated_or_incomplete_write_flags(self):
        for extras in (("--app", MID), ("--apply",), ("--apply", "bad"), ("--apply", GAME, *self.apply), ("--pub",),
                       ("--reconcile", *self.apply), ("--bundle", "build")):
            with self.subTest(extras=extras), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                self.invoke(*self.create, *extras)
        session.Session.assert_not_called()

    def test_create_validation(self):
        for html in [FORM + ITEM, FORM.replace("rs", "bad"), FORM.replace('name="source"', ""),
                     FORM.replace('simpleio="true"', 'simpleio="false"'), FORM.replace("Amazons", "Other")]:
            self.client.html.return_value = html
            with self.assertRaises(ValueError):
                self.invoke(*self.create)
        self.client.html.return_value = FORM
        for text in ("  ", "x" * 101):
            with self.assertRaises(ValueError):
                self.invoke(*self.create, "--description", text)
        self.client.fetch.assert_not_called()

    def test_requires_unchanged_preview_and_verified_owner(self):
        with self.assertRaisesRegex(ValueError, "[Pp]review"):
            self.invoke(*self.create, *self.apply)
        self.invoke(*self.create)
        self.client.require.side_effect = ValueError("wrong account")
        with self.assertRaisesRegex(ValueError, "wrong account"):
            self.invoke(*self.create, "--apply", GAME)
        self.client.require.assert_called_with(GAME)
        self.client.require.side_effect = None
        for extras in [("--public",), ("--persistent",), ("--description", "different")]:
            with self.assertRaises(ValueError):
                self.invoke(*self.create, *extras, *self.apply)
        self.source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "[Pp]review"):
            self.invoke(*self.create, *self.apply)
        self.client.fetch.assert_not_called()

    def test_create_wire_contract(self):
        cases = json.loads((Path(__file__).parent / "fixtures/bot_switches.json").read_text(encoding="utf8"))
        for flags, expected in cases["cases"].items():
            with self.subTest(flags=flags):
                plan = dict(bot_id=None, description="Example", name="Demo", game_id=GAME, language="rs",
                            filename="bot.rs", simple_io=flags[0] == "1", persistent=flags[1] == "1",
                            open_source=flags[2] == "1")
                request = publish.submission(plan, CODE)
                head = ("Content-Type: " + request["content_type"] + "\r\n\r\n").encode()
                msg = BytesParser(policy=policy.default).parsebytes(head + request["data"])
                self.assertEqual(msg.get_content_type(), "multipart/form-data")
                fields = {}
                for part in msg.iter_parts():
                    name = part.get_param("name", header="content-disposition")
                    self.assertNotIn(name, fields)
                    fields[name] = part.get_payload(decode=True)
                self.assertEqual(fields, dict(id=b"", name=b"Demo", game=GAME.encode(), extension=b"rs",
                                              description=b"Example", code=b"", source=CODE,
                                              **{k: v.encode() for k, v in expected.items()}))

    def test_form_checks_controls_independently_of_html_value(self):
        for value in ("on", "true"):
            self.client.html.return_value = FORM.replace('name="simpleio"', f'name="simpleio" value="{value}"')
            self.assertTrue(self.invoke(*self.create)["simple_io"])
        for attr in ('disabled', 'type="text"'):
            self.client.html.return_value = FORM.replace('name="enable_keep_running"', f'name="enable_keep_running" {attr}')
            with self.assertRaises(ValueError):
                self.invoke(*self.create, "--persistent")
        self.client.fetch.assert_not_called()

    def test_create_readback_and_duplicate(self):
        self.invoke(*self.create)
        self.client.require.side_effect = [FORM, listing(LIVE)]
        self.client.fetch.side_effect = [(b"<pre>" + SUCCESS + b"</pre>", {}), (CODE, headers("rs"))]
        receipt = self.invoke(*self.create, *self.apply)
        self.assertEqual(receipt["version_id"], VER)
        self.assertEqual(receipt["compilation"], "unknown")
        create, read = self.client.fetch.call_args_list
        self.assertEqual(create.args, ("/mybots/create",))
        body = create.kwargs["data"]
        self.assertIn(b'name="simpleio"\r\n\r\ntrue', body)
        self.assertIn(CODE, body)
        self.assertNotIn(b'opensource', body)
        self.assertNotIn(b'enable_keep_running', body)
        self.assertEqual(read.args, (f"/mybots/viewsrc/{BOT}/0?download=true",))
        self.client.require.side_effect = None
        with self.assertRaises(ValueError):
            self.invoke(*self.create, *self.apply)
        self.assertEqual(self.client.fetch.call_count, 2)

    def test_json_public_persistent_create(self):
        args = (*self.create[:-2], "json", self.source, "--public", "--persistent", "--description", "New")
        self.invoke(*args)
        self.client.fetch.side_effect = [(SUCCESS, {}), (CODE, headers("rs"))]
        self.live.return_value = dict(LIVE, simple_io=False, open_source=True, persistent=True, description="New")
        self.client.require.side_effect = [FORM, listing(self.live.return_value)]
        self.invoke(*args, *self.apply)
        body = self.client.fetch.call_args_list[0].kwargs["data"]
        self.assertNotIn(b'name="simpleio"', body)
        for field in ("opensource", "enable_keep_running"):
            self.assertIn(f'name="{field}"\r\n\r\ntrue'.encode(), body)

    def test_update_requires_current_version_and_preserves_settings(self):
        self.client.html.return_value = self.client.require.return_value = FORM + ITEM
        before = dict(LIVE, version_id=MID, persistent=True, description="old")
        self.live.return_value = before
        preview = self.invoke(*self.update)
        self.assertEqual((preview["base_version_id"], preview["expected_version"]), (MID, 1))
        self.assertTrue(preview["persistent"])
        for changes in [dict(author_id=BOT), dict(version_id=VER), dict(open_source=True),
                        dict(disabled=True), dict(description="other"), dict(simple_io=False), dict(persistent=False)]:
            self.live.return_value = before
            self.invoke(*self.update)
            self.live.return_value = dict(before, **changes)
            with self.assertRaises(ValueError):
                self.invoke(*self.update, *self.apply)
        self.client.fetch.assert_not_called()
        self.live.return_value = before
        self.invoke(*self.update)
        after = dict(before, version_id=VER, version=1, history=[(MID, False), (VER, False)])
        self.live.side_effect = [before, after]
        self.client.require.side_effect = [FORM + ITEM, listing(after)]
        self.client.fetch.side_effect = [(SUCCESS, {}), (CODE, headers("rs"))]
        self.assertEqual(self.invoke(*self.update, *self.apply)["version"], 1)
        body = self.client.fetch.call_args_list[0].kwargs["data"]
        self.assertIn(BOT.encode(), body)
        self.assertIn(b'name="description"\r\n\r\nold', body)
        for key in ("name", "game", "extension", "opensource", "simpleio", "enable_keep_running"):
            self.assertNotIn(f'name="{key}"'.encode(), body)
        with self.assertRaises(ValueError):
            self.invoke(*self.update, "--reconcile")
        self.assertEqual(self.client.fetch.call_count, 2)

    def test_update_conflicting_account_page_never_posts(self):
        self.client.html.return_value = FORM + ITEM
        self.invoke(*self.update)
        for extra in ('data-opensrc="true"', 'data-ext="cpp17"', 'data-opensrc="invalid"'):
            self.client.require.return_value = FORM + ITEM.replace("<a ", f"<a {extra} ")
            with self.assertRaises(ValueError):
                self.invoke(*self.update, *self.apply)
        self.client.require.return_value = FORM + ITEM.replace("</a>", '<span itemprop="version">3</span></a>')
        with self.assertRaises(ValueError):
            self.invoke(*self.update, *self.apply)
        self.client.fetch.assert_not_called()

    def test_public_update_requires_explicit_consent(self):
        with self.assertRaises(ValueError):
            self.invoke(*self.update)
        self.client.html.return_value = self.client.require.return_value = FORM + ITEM
        with self.assertRaises(ValueError):
            self.invoke(*self.update, "--public")
        self.live.return_value = dict(LIVE, open_source=True)
        preview = self.invoke(*self.update)
        self.assertFalse(preview["ready_to_submit"])
        self.assertIn("--public", preview["warning"])
        with self.assertRaisesRegex(ValueError, "--public"):
            self.invoke(*self.update, *self.apply)
        with self.assertRaisesRegex(ValueError, "[Pp]review"):
            self.invoke(*self.update, "--public", *self.apply)
        self.assertTrue(self.invoke(*self.update, "--public")["ready_to_submit"])
        self.client.fetch.assert_not_called()

    def test_timeout_reconcile_without_reposting_or_requiring_source(self):
        self.invoke(*self.create)
        self.client.fetch.side_effect = Uncertain()
        for extra in (self.apply, self.apply, ()):
            with self.assertRaisesRegex(Uncertain, "reconcile"):
                self.invoke(*self.create, *extra)
        self.assertEqual(self.client.fetch.call_count, 1)
        self.client.require.return_value = FORM + ITEM
        self.client.html.return_value = listing(LIVE)
        self.client.fetch.side_effect = [(b"other", headers("rs")), (CODE, headers("rs"))]
        self.source.unlink()
        with self.assertRaises(Uncertain):
            self.invoke(*self.create, "--reconcile")
        with self.assertRaises(ValueError):
            self.invoke(*self.update, "--reconcile")
        receipt = self.invoke(*self.create, "--reconcile")
        self.assertTrue(receipt["reconciled"])
        self.assertEqual(receipt["bot_id"], BOT)
        with self.assertRaises(ValueError):
            self.invoke(*self.create, "--reconcile")
        self.assertEqual(sum("data" in call.kwargs for call in self.client.fetch.call_args_list), 1)

    def test_pending_create_stops_publish_to_same_bot(self):
        self.invoke(*self.create)
        self.client.fetch.side_effect = Uncertain()
        with self.assertRaises(Uncertain):
            self.invoke(*self.create, *self.apply)
        self.client.html.return_value = self.client.require.return_value = FORM + ITEM
        for extra in ((), self.apply):
            with self.assertRaisesRegex(Uncertain, "create"):
                self.invoke(*self.update, *extra)
        self.client.fetch.assert_called_once()

    def test_conflicting_response_id_is_preserved_on_reconcile(self):
        self.invoke(*self.create)
        self.client.require.side_effect = [FORM, FORM + ITEM, FORM + ITEM]
        self.client.fetch.return_value = (SUCCESS.replace(BOT.encode(), GAME.encode()), {})
        with self.assertRaises(Uncertain):
            self.invoke(*self.create, *self.apply)
        with self.assertRaises(Uncertain):
            self.invoke(*self.create, "--reconcile")
        self.client.fetch.assert_called_once()

    def test_explicit_rejection_requires_fresh_preview(self):
        self.invoke(*self.create)
        self.client.fetch.return_value = (b'{"success":false}', {})
        with self.assertRaises(forms.Rejected):
            self.invoke(*self.create, *self.apply)
        with self.assertRaisesRegex(ValueError, "[Pp]review"):
            self.invoke(*self.create, *self.apply)
        self.assertTrue(self.invoke(*self.create)["dry_run"])
        self.client.fetch.assert_called_once()

    def test_rejected_or_malformed_responses_do_not_echo_server_text(self):
        for raw in [b'{"success":false,"message":"secret"}', b"<html>secret</html>", b'{"success":"secret"}']:
            with self.assertRaises(ValueError) as failure:
                forms.result(raw)
            self.assertNotIn("secret", str(failure.exception))
