"""Offline game catalog, official documentation and judge access."""

import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cli_helpers import BOT, GAME, cli, skill
from _botzone import RateLimited, catalog, game_info, session, wiki_page
from _botzone.session import AuthRequired

game = skill("game")
ROWS = [catalog.Row(game_id=GAME, cells=["Amazons (亚马逊棋)", "2"], props=["name", "numberOfPlayers"]),
        catalog.Row(game_id=BOT, cells=["Other (其他棋)", "2 - 4"], props=["name", "numberOfPlayers"])]


def detail(text):
    return f'''<a href="https://wiki.botzone.org.cn/index.php?title=Other">ignored</a>
    <a href="/game/ranklist/{GAME}">board</a>
    <div style="width: 100%; min-height: 400px">{text}</div><p>outside</p>'''


def link(title):
    return f'<a href="http://wiki.botzone.org.cn/index.php?title={title}">Wiki</a>'


def article(title="Amazons", html="<p>rules</p>"):
    return json.dumps({"parse": {"title": title, "text": {"*": html}}}).encode()


class Games(unittest.TestCase):
    def setUp(self):
        for ctx in (patch.object(catalog, "fetch", return_value=ROWS),
                    patch.object(game_info, "page", return_value=detail(link("Amazons"))),
                    patch.object(game_info, "wiki_page", return_value=article()),
                    patch.object(game_info, "Session", side_effect=AssertionError("unexpected login"))):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_catalog_and_lookup_reuse_game_names_without_login(self):
        result = cli(game, "list")
        self.assertEqual([g["max_players"] for g in result["games"]], [2, 4])
        game_info.page.assert_not_called()
        for name in ("亚马逊棋", "amazons", GAME):
            info = cli(game, "info", name)
            self.assertEqual(info["game_id"], GAME)
            self.assertEqual(info["wiki"], "https://wiki.botzone.org.cn/index.php?title=Amazons")
            game_info.page.assert_called_with("/game/Amazons")
        self.assertEqual(game_info.wiki_page.call_count, 3)
        game_info.wiki_page.assert_called_with("Amazons", metadata_only=True)

    def test_unknown_and_ambiguous_games_never_choose_a_match(self):
        for name in ("棋", "missing", " "):
            with self.assertRaises(ValueError):
                cli(game, "rules", name)
        game_info.page.assert_not_called()
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            cli(game, "judge")

    def test_wrong_game_or_missing_html(self):
        for html in ("", detail(link("Amazons")).replace(GAME, BOT), detail("载入游戏详情失败，错误：ENOENT")):
            game_info.page.return_value = html
            with self.assertRaises(ValueError):
                cli(game, "rules", GAME)
        game_info.wiki_page.assert_not_called()

    def test_rules_follow_named_article_and_leave_code_as_text(self):
        game_info.page.return_value = detail(link("Amazons/en") + link("Amazons"))
        html = '<script>discard()</script><h2>交互</h2><pre>if (a &lt; b) {\n  run();\n}</pre>'
        game_info.wiki_page.return_value = article(html=html)
        result = cli(game, "rules", "亚马逊棋")
        game_info.wiki_page.assert_called_once_with("Amazons", metadata_only=False)
        self.assertTrue(result["source"].endswith("?title=Amazons"))
        self.assertIn("if (a < b) {\n  run();\n}", result["text"])
        self.assertNotIn("discard()", result["text"])

    def test_inline_rules_ignore_external_links_and_navigation(self):
        game_info.page.return_value = detail(
            '<a href="http://wiki.botzone.org.cn.example/index.php?title=Other">外链</a>'
            '<div>动作说明<script>hidden</script></div><p>结束</p>')
        result = cli(game, "rules", GAME)
        self.assertEqual(result["text"], "外链动作说明\n结束")
        self.assertIsNone(result["wiki"])
        game_info.wiki_page.assert_not_called()

    def test_unreadable_article_does_not_produce_rules(self):
        for body in (b"bad", b'{"error":{}}', b'{"parse":{"text":{"*":""}}}'):
            game_info.wiki_page.return_value = body
            with self.assertRaises(ValueError):
                cli(game, "rules", GAME)
        game_info.page.return_value = detail(link("X") + link("Y"))
        with self.assertRaises(ValueError):
            cli(game, "rules", GAME)

    def test_nested_wiki_controls_are_removed_without_normalizing_code(self):
        html = ('<div id="toc"><div>目录</div><a>跳转</a></div>'
                '<h2>简单交互<span class="mw-editsection"><span>[</span>编辑<span>]</span></span></h2>'
                '<p>输入格式</p><pre>  x &lt; y\n\n\n<span class="k">    next()</span>\n</pre>')
        game_info.wiki_page.return_value = article(html=html)
        self.assertEqual(cli(game, "rules", GAME)["text"], "简单交互\n输入格式\n  x < y\n\n\n    next()\n")

    def test_missing_rules_do_not_hide_player_counts(self):
        game_info.page.return_value = detail("载入游戏详情失败，错误：ENOENT")
        info = cli(game, "info", GAME)
        self.assertEqual((info["min_players"], info["max_players"]), (2, 2))
        self.assertIsNone(info["wiki"])
        with self.assertRaisesRegex(ValueError, "No verifiable rules"):
            cli(game, "rules", GAME)
        game_info.wiki_page.assert_not_called()

    def test_truncated_pages_never_return_partial_programs(self):
        for raw in ("<pre>begin", '<div id="toc"><div>index</div>'):
            game_info.wiki_page.return_value = article(html=raw)
            with self.assertRaisesRegex(ValueError, "/game/Amazons"):
                cli(game, "rules", GAME)
        game_info.page.return_value = detail("<div>truncated")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cli(game, "rules", GAME)

    def test_duplicate_titles_and_language_choices(self):
        game_info.page.return_value = detail(link("Amazons/en") + link("Amazons") * 2)
        result = cli(game, "info", "AMAZONS")
        self.assertEqual(result["wiki"], "https://wiki.botzone.org.cn/index.php?title=Amazons")
        game_info.wiki_page.assert_called_once_with("Amazons", metadata_only=True)
        game_info.page.return_value = detail(link("Amazons/en") + link("Amazons/zh-cn"))
        game_info.wiki_page.return_value = article("Amazons/zh-cn")
        cli(game, "rules", GAME)
        game_info.wiki_page.assert_called_with("Amazons/zh-cn", metadata_only=False)

    def test_single_cross_reference_is_not_the_rules(self):
        for other in ("Ataxx", "Bot", "Amazons-Variant", "Amazons/Other", "Amazons/en/Other"):
            with self.subTest(title=other):
                game_info.page.return_value = detail("<p>本页的规则正文</p>" + link(other))
                self.assertIsNone(cli(game, "info", GAME)["wiki"])
                rules = cli(game, "rules", GAME)
                self.assertEqual(rules["text"], "本页的规则正文")
                self.assertTrue(rules["source"].endswith("/game/Amazons"))
                self.assertIsNone(rules["wiki"])
        game_info.wiki_page.assert_not_called()

    def test_links_in_sentences_and_code_survive_fallback(self):
        ref = link("Bot")
        game_info.page.return_value = detail(
            f"<p>按{ref}格式输入。</p><p>{ref}格式也可以。</p><pre>{ref}</pre><p> {ref} </p>")
        self.assertEqual(cli(game, "rules", GAME)["text"], "按Wiki格式输入。\nWiki格式也可以。\nWiki")
        game_info.wiki_page.assert_not_called()

    def test_only_link_boilerplate_is_not_a_rule(self):
        for content in (link("Bot"), link("Bot") + link("Ataxx"), "规则请见" + link("Other"),
                        '<h3>游戏规则与样例程序</h3><p>请前往Botzone维基页面查看：' + link("Other") + "</p>"):
            game_info.page.return_value = detail(content)
            with self.assertRaisesRegex(ValueError, "/game/Amazons"):
                cli(game, "rules", GAME)
        game_info.wiki_page.assert_not_called()

    def test_redirect_to_another_game_or_missing_title(self):
        for title in ("Ataxx", "Amazons2", "Bot", None, 123):
            with self.subTest(title=title):
                game_info.wiki_page.return_value = article(title, "<p>wrong game</p>")
                game_info.page.return_value = detail(link("Amazons"))
                info = cli(game, "info", GAME)
                self.assertIsNone(info["wiki"])
                self.assertIn("warning", info)
                with self.assertRaisesRegex(ValueError, "/game/Amazons"):
                    cli(game, "rules", GAME)
                game_info.page.return_value = detail("<p>本局规则</p>" + link("Amazons"))
                rules = cli(game, "rules", GAME)
                self.assertTrue(rules["source"].endswith("/game/Amazons"))
                self.assertEqual(rules["text"], "本局规则")
                self.assertNotIn("wrong game", str(rules))

    def test_verified_language_redirect_is_used_for_both_commands(self):
        game_info.page.return_value = detail(link("Bot") + link("Amazons/en"))
        game_info.wiki_page.return_value = article("Amazons/zh-cn", "<pre>move()</pre>")
        info = cli(game, "info", GAME)
        game_info.wiki_page.assert_called_once_with("Amazons/en", metadata_only=True)
        rules = cli(game, "rules", GAME)
        self.assertEqual(info["wiki"], rules["source"])
        self.assertEqual(parse_qs(urlsplit(rules["source"]).query)["title"], ["Amazons/zh-cn"])
        self.assertEqual(rules["text"], "move()")

    def test_chinese_title_is_matched_exactly(self):
        game_info.page.return_value = detail(link("亚马逊棋") + link("AmazonsTraining"))
        game_info.wiki_page.return_value = article("亚马逊棋", "<p>正确规则</p>")
        self.assertEqual(cli(game, "rules", GAME)["text"], "正确规则")
        game_info.wiki_page.assert_called_once_with("亚马逊棋", metadata_only=False)

    def test_metadata_only_request_excludes_text(self):
        with patch("_botzone._read", return_value=(b"{}", {})) as read:
            wiki_page("Amazons", metadata_only=True)
        origin, path, headers, _ = read.call_args.args
        self.assertEqual(origin, "https://wiki.botzone.org.cn")
        self.assertEqual(parse_qs(urlsplit(path).query)["prop"], ["displaytitle"])
        self.assertNotIn("Cookie", headers)

    def test_info_when_wiki_is_down_preserves_basics_except_rate_limit(self):
        game_info.wiki_page.side_effect = ValueError("no connection")
        result = cli(game, "info", GAME)
        self.assertIsNone(result["wiki"])
        self.assertEqual(result["min_players"], 2)
        game_info.wiki_page.side_effect = RateLimited("stop")
        with self.assertRaises(RateLimited):
            cli(game, "info", GAME)

    def test_wiki_rate_limit_stops_without_login_or_retry(self):
        game_info.wiki_page.side_effect = RateLimited("Pause requests")
        with self.assertRaises(RateLimited):
            cli(game, "rules", GAME)
        game_info.wiki_page.assert_called_once_with("Amazons", metadata_only=False)
        game_info.Session.assert_not_called()

    def test_wiki_request_cannot_change_host_or_leak_credentials(self):
        title = "Other&action=bad#//example.org/"
        with patch("_botzone._read", return_value=(b"{}", {})) as read:
            wiki_page(title)
        origin, path, headers, _ = read.call_args.args
        self.assertEqual(origin, "https://wiki.botzone.org.cn")
        query = parse_qs(urlsplit(path).query)
        self.assertEqual(query["action"], ["parse"])
        self.assertEqual(query["page"], [title])
        self.assertNotIn("Cookie", headers)

    def test_judge_only_reads_identity_and_requested_game(self):
        client = session.Session(cookie="mock=test")
        inventory = f'<div id="games"><a href="/user/{BOT}">owner</a></div>'.encode()
        replies = [(inventory, {}), (b'{"success":true,"message":"example judge"}', {})]
        with patch.object(game_info, "Session", return_value=client), \
                patch.object(session, "request", side_effect=replies) as request, \
                patch.object(session.time, "sleep"):
            self.assertEqual(cli(game, "judge", GAME)["code"], "example judge")
        self.assertEqual([c.args[0] for c in request.call_args_list],
                         ["/mybots", f"/game/viewsrc/?game={GAME}&typ=judge"])
        self.assertTrue(all(set(c.kwargs) == {"cookie"} for c in request.call_args_list))

    def test_judge_requires_login_and_checks_platform_response(self):
        with patch.object(game_info, "Session") as mock:
            client = mock.return_value
            client.identity.side_effect = AuthRequired()
            with self.assertRaises(AuthRequired):
                cli(game, "judge", "Amazons")
            client.fetch.assert_not_called()
            client.identity.side_effect = None
            for data in (b'{"success":false,"message":"private"}', b'{"success":true,"binary":true}',
                         b"<html>error", b'{"success":true,"message":null}'):
                client.fetch.return_value = data, {}
                with self.assertRaises(ValueError) as e:
                    cli(game, "judge", GAME)
                self.assertNotIn("private", str(e.exception))
            client.fetch.return_value = b'{"success":true,"message":"code"}', {}
            self.assertEqual(cli(game, "judge", GAME)["code"], "code")
            client.fetch.assert_called_with(f"/game/viewsrc/?game={GAME}&typ=judge")
