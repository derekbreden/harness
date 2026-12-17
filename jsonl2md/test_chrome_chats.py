"""Offline unit tests for Chrome web chat capture (chrome_chats.py + jsonl2md CLI)."""

from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import chrome_chats as cc
import jsonl2md as jm


def _connected_status(browsers=None):
    return json.dumps({
        "connected": True,
        "extension": {
            "browserConnected": True,
            "browsers": browsers or [
                {"id": "chrome-main", "name": "Chrome Main", "connected": True}
            ],
        },
        "nextStep": None,
    })


class UrlAndParsingTests(unittest.TestCase):
    def test_detect_site_variants(self):
        self.assertEqual(
            cc.detect_site("https://claude.ai/chat/11111111-2222-3333-4444-555555555555?foo=1"),
            ("claude", "https://claude.ai/chat/11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-555555555555"),
        )
        self.assertEqual(
            cc.detect_site("https://gemini.google.com/app/deadbeef00112233"),
            ("gemini", "https://gemini.google.com/app/deadbeef00112233", "deadbeef00112233"),
        )
        self.assertEqual(
            cc.detect_site("https://gemini.google.com/u/1/app/deadbeef00112233"),
            ("gemini", "https://gemini.google.com/u/1/app/deadbeef00112233", "deadbeef00112233"),
        )
        self.assertEqual(
            cc.detect_site("https://chatgpt.com/c/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            ("chatgpt", "https://chatgpt.com/c/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
        )
        self.assertEqual(
            cc.detect_site("https://chat.openai.com/c/abc-123"),
            ("chatgpt", "https://chat.openai.com/c/abc-123", "abc-123"),
        )
        self.assertEqual(cc.detect_site("https://example.com/chat/123"), (None, "", ""))
        self.assertEqual(cc.detect_site("Not a URL"), (None, "", ""))

    def test_parse_execute_output(self):
        self.assertEqual(cc.parse_execute_output('tab: 99\n\n{"a": 1}\n'), {"a": 1})
        self.assertEqual(
            cc.parse_execute_output('tab: 99\n\n{"a": 2}\n\nPage: moved from a to b'),
            {"a": 2},
        )
        with self.assertRaises(cc.ChromeError):
            cc.parse_execute_output("tab: 99\n\n")
        with self.assertRaises(cc.ChromeError):
            cc.parse_execute_output("not json at all")

    def test_clean_page_title(self):
        self.assertEqual(cc.clean_page_title("claude", "Design Notes - Claude"), "Design Notes")
        self.assertEqual(cc.clean_page_title("gemini", "Trip Plan - Google Gemini"), "Trip Plan")
        self.assertEqual(cc.clean_page_title("gemini", "Google Gemini", "abc123"), "abc123")
        self.assertEqual(cc.clean_page_title("chatgpt", "Refactor Plan | ChatGPT"), "Refactor Plan")
        self.assertEqual(cc.clean_page_title("chatgpt", "ChatGPT", "cid-9"), "cid-9")


class CleanerTests(unittest.TestCase):
    def test_clean_claude_turn_strips_ui_noise_and_keeps_quotes(self):
        user = cc.clean_claude_turn("user", "Tell me more.", quotes=["first line"])
        self.assertEqual(user, "> [Quote] first line\n\nTell me more.")

        raw_assistant = (
            "Claude responded: Summary heading\n"
            "Searched past chats, read memory\n"
            "\ue001\n"
            "Real reply line one.\n"
            "A preview card is available — press Tab until focus enters the card, Escape to return.\n"
            "Batch — 4 actions\n"
            "+3\n"
            "Real reply line two.\n"
            "Claude saved a memory about something.\n"
            "10 minutes ago\n"
            "Claude is AI and can make mistakes.\n"
            "Opus 5.5\n"
        )
        self.assertEqual(
            cc.clean_claude_turn("assistant", raw_assistant),
            "Real reply line one.\nReal reply line two.",
        )

    def test_clean_gemini_turn_handles_quote_and_sr_preview(self):
        raw_user = "Earlier snippet\nYou said Earlier…\n\nActual reply text."
        self.assertEqual(
            cc.clean_gemini_turn("user", raw_user),
            "> [Quote] Earlier snippet\n\nActual reply text.",
        )
        self.assertEqual(
            cc.clean_gemini_turn("user", "You said Plain ask\n\nPlain ask"),
            "Plain ask",
        )
        self.assertEqual(
            cc.clean_gemini_turn("assistant", "Gemini said\n\nClean response.\n\n\n\nSecond para."),
            "Clean response.\n\nSecond para.",
        )

    def test_clean_chatgpt_turn_and_virtualized_block(self):
        self.assertEqual(cc.clean_chatgpt_turn("user", "You said:\n\nHello"), "Hello")
        self.assertEqual(cc.clean_chatgpt_turn("assistant", "ChatGPT said:\n\nWorld"), "World")
        block = (
            "Tue, Dec 1 at 11:20 PM\n"
            "You said:\n"
            "Summarize the diff.\n"
            "Worked for 4m 10s\n"
            "ChatGPT said:\n\n"
            "Three files changed.\n"
        )
        self.assertEqual(
            cc.normalize_extracted_turns("chatgpt", [{"role": "block", "text": block}]),
            [("user", "Summarize the diff."), ("assistant", "Three files changed.")],
        )

    def test_slice_from_turn(self):
        turns = [
            ("user", "u1"),
            ("assistant", "a1"),
            ("user", "u2"),
            ("assistant", "a2"),
            ("user", "u3"),
            ("assistant", "a3"),
        ]
        self.assertEqual(cc.slice_from_turn(turns, 1), turns)
        self.assertEqual(cc.slice_from_turn(turns, 2), turns[2:])
        self.assertEqual(cc.slice_from_turn(turns, 3), turns[4:])
        self.assertEqual(cc.slice_from_turn(turns, 4), [])


class RunnerMockTests(unittest.TestCase):
    def test_ensure_connected_surfaces_next_step(self):
        def fake_runner(args, **kwargs):
            return json.dumps({
                "connected": False,
                "extension": {"browserConnected": False, "browsers": []},
                "nextStep": "Run `browse pair` to connect Chrome.",
            })

        with self.assertRaises(cc.ChromeError) as ctx:
            cc.ensure_connected(runner=fake_runner)
        self.assertIn("browse pair", str(ctx.exception))

    def test_ensure_connected_unknown_browser(self):
        def fake_runner(args, **kwargs):
            return _connected_status()

        with self.assertRaises(cc.ChromeError) as ctx:
            cc.ensure_connected(runner=fake_runner, browser="missing-browser")
        self.assertIn("chrome-main", str(ctx.exception))

    def test_tab_is_closed_even_when_execute_fails(self):
        closed_tabs = []

        def fake_runner(args, **kwargs):
            if args[0] == "status":
                return _connected_status()
            if args[0] == "tabs":
                payload = json.loads(args[2])
                if payload["action"] == "new":
                    return json.dumps({"tab": 777})
                if payload["action"] == "close":
                    closed_tabs.append(payload["tab"])
                    return json.dumps({"closed": [payload["tab"]]})
            if args[0] == "execute":
                raise cc.ChromeError("simulated script failure")
            raise AssertionError(f"unexpected args: {args}")

        with self.assertRaises(cc.ChromeError):
            cc.fetch_chrome_chat("https://gemini.google.com/app/deadbeef01", runner=fake_runner)
        self.assertEqual(closed_tabs, [777])

    def _chatgpt_runner(self, payload, closed_tabs):
        def fake_runner(args, **kwargs):
            if args[0] == "status":
                return _connected_status()
            if args[0] == "tabs":
                tab = json.loads(args[2])
                if tab["action"] == "new":
                    return json.dumps({"tab": 778})
                closed_tabs.append(tab["tab"])
                return json.dumps({"closed": [tab["tab"]]})
            if args[0] == "execute":
                return "tab: 778\n\n" + json.dumps(payload)
            raise AssertionError(f"unexpected args: {args}")

        return fake_runner

    def test_chatgpt_thread_read_in_several_windows_keeps_every_turn_in_order(self):
        payload = {
            "url": "https://chatgpt.com/c/abc-123",
            "title": "Long thread",
            "complete": True,
            "turns": [
                {"role": "block", "text": "Yesterday 7:44 PM\nYou said:\nFirst question\nWorked for 2m 50s\nChatGPT said:\n\nFirst answer\n"},
                {"role": "block", "text": "You said:\nSecond question\nChatGPT said:\n\nSecond answer\n"},
                {"role": "block", "text": "You said:\nThird question\nChatGPT said:\n\nThird answer\n"},
            ],
        }
        closed_tabs = []
        chat = cc.fetch_chrome_chat(
            "https://chatgpt.com/c/abc-123", runner=self._chatgpt_runner(payload, closed_tabs)
        )
        self.assertEqual(
            chat["turns"],
            [
                ("user", "First question"),
                ("assistant", "First answer"),
                ("user", "Second question"),
                ("assistant", "Second answer"),
                ("user", "Third question"),
                ("assistant", "Third answer"),
            ],
        )
        self.assertEqual(closed_tabs, [778])

    def test_chatgpt_thread_that_never_settles_is_refused_not_written_partial(self):
        payload = {
            "url": "https://chatgpt.com/c/abc-123",
            "title": "Long thread",
            "complete": False,
            "turns": [{"role": "block", "text": "You said:\nMiddle question\nChatGPT said:\n\nMiddle answer\n"}],
        }
        closed_tabs = []
        with self.assertRaises(cc.ChromeError) as ctx:
            cc.fetch_chrome_chat(
                "https://chatgpt.com/c/abc-123", runner=self._chatgpt_runner(payload, closed_tabs)
            )
        self.assertIn("whole thread", str(ctx.exception))
        self.assertEqual(closed_tabs, [778])

    def test_list_and_resolve_with_mock_runner(self):
        calls = []

        def fake_runner(args, **kwargs):
            calls.append(args[0])
            if args[0] == "status":
                return _connected_status()
            if args[0] == "tabs":
                payload = json.loads(args[2])
                if payload["action"] == "new":
                    return json.dumps({"tab": 101 if "claude" in payload["url"] else 102})
                return json.dumps({"closed": [payload["tab"]]})
            if args[0] == "execute":
                tab = args[2]
                if tab == "101":
                    return 'tab: 101\n\n' + json.dumps({
                        "site": "claude",
                        "origin": "https://claude.ai",
                        "items": [{"id": "cid-1", "title": "Shared Name", "href": "/chat/cid-1"}],
                    })
                return 'tab: 102\n\n' + json.dumps({
                    "site": "gemini",
                    "origin": "https://gemini.google.com",
                    "items": [
                        {"id": "gid-1", "title": "Shared Name", "href": "/app/gid-1"},
                        {"id": "gid-2", "title": "Unique Gemini", "href": "/app/gid-2"},
                    ],
                })
            raise AssertionError(f"unexpected args: {args}")

        # Direct URL does not call list_chrome_chats.
        direct = cc.resolve_chrome_target("https://gemini.google.com/app/gid-2", runner=fake_runner)
        self.assertEqual(direct["site"], "gemini")
        self.assertEqual(direct["id"], "gid-2")
        self.assertEqual(calls, [])

        # URL with mismatched --site fails loud.
        with self.assertRaises(cc.ChromeError):
            cc.resolve_chrome_target("https://gemini.google.com/app/gid-2", site="claude", runner=fake_runner)

        # Listing gemini returns normalized URLs.
        listed = cc.list_chrome_chats(site="gemini", limit=10, runner=fake_runner)
        self.assertEqual(len(listed), 2)
        self.assertEqual(listed[0]["url"], "https://gemini.google.com/app/gid-1")

        # Title collision across sites fails loud.
        with patch.object(cc, "SITES", ("claude", "gemini")):
            with self.assertRaises(cc.ChromeError) as ctx:
                cc.resolve_chrome_target("Shared Name", site="all", runner=fake_runner)
            self.assertIn("matches 2 Chrome chats", str(ctx.exception))


class CliIntegrationTests(unittest.TestCase):
    def test_export_chrome_chat_writes_file_and_supports_tail_from_turn_and_stdout(self):
        fake_chat = {
            "site": "gemini",
            "id": "gid-9",
            "title": "Sample: Thread/Name",
            "url": "https://gemini.google.com/app/gid-9",
            "turns": [
                ("user", "First ask"),
                ("assistant", "First reply"),
                ("user", "Second ask"),
                ("assistant", "Second reply"),
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(jm, "fetch_chrome_chat", return_value=fake_chat):
                # File export with --from-turn 2
                args = Namespace(
                    target="https://gemini.google.com/app/gid-9",
                    site="all",
                    all=False,
                    limit=30,
                    from_turn=2,
                    tail=None,
                    compact=0,
                    out=tmpdir,
                    browser=None,
                    timeout=90,
                )
                out_buf = io.StringIO()
                with redirect_stdout(out_buf):
                    rc = jm.cmd_export_chrome_chat(args)
                self.assertEqual(rc, 0)
                written = out_buf.getvalue().strip()
                self.assertTrue(written.endswith("Sample_ Thread_Name.md"))
                with open(written, encoding="utf-8") as fh:
                    content = fh.read()
                self.assertNotIn("First ask", content)
                self.assertIn("# User\n\n---\n\nSecond ask", content)
                self.assertIn("# Assistant\n\n---\n\nSecond reply", content)

                # Stdout export with --tail 2
                args_tail = Namespace(**{**vars(args), "from_turn": 0, "tail": 2})
                tail_buf = io.StringIO()
                with redirect_stdout(tail_buf):
                    rc2 = jm.cmd_export_chrome_chat(args_tail)
                self.assertEqual(rc2, 0)
                self.assertIn("Second ask", tail_buf.getvalue())
                self.assertNotIn("First ask", tail_buf.getvalue())

                # Stdout export with --out -
                args_dash = Namespace(**{**vars(args), "from_turn": 0, "tail": None, "out": "-"})
                dash_buf = io.StringIO()
                with redirect_stdout(dash_buf):
                    rc3 = jm.cmd_export_chrome_chat(args_dash)
                self.assertEqual(rc3, 0)
                self.assertIn("First ask", dash_buf.getvalue())
                self.assertIn("Second reply", dash_buf.getvalue())

    def test_list_chrome_chats_json_and_table(self):
        sample = [
            {"site": "gemini", "id": "g1", "title": "Alpha", "url": "https://gemini.google.com/app/g1"},
            {"site": "claude", "id": "c1", "title": "Beta", "url": "https://claude.ai/chat/c1"},
        ]
        with patch.object(jm, "list_chrome_chats", return_value=sample):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = jm.cmd_list_chrome_chats(Namespace(site="all", limit=10, browser=None, json=True))
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue()), sample)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = jm.cmd_list_chrome_chats(Namespace(site="all", limit=10, browser=None, json=False))
            self.assertEqual(rc2, 0)
            self.assertIn("gemini  Alpha  https://gemini.google.com/app/g1", buf2.getvalue())

    def test_export_chrome_chat_error_returns_nonzero(self):
        with patch.object(jm, "resolve_chrome_target", side_effect=cc.ChromeError("not connected")):
            err = io.StringIO()
            with redirect_stderr(err):
                rc = jm.cmd_export_chrome_chat(
                    Namespace(
                        target="Missing",
                        site="gemini",
                        all=False,
                        limit=30,
                        from_turn=0,
                        tail=None,
                        compact=0,
                        out=".",
                        browser=None,
                        timeout=90,
                    )
                )
            self.assertEqual(rc, 1)
            self.assertIn("not connected", err.getvalue())


if __name__ == "__main__":
    unittest.main()
