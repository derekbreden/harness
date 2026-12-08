"""Four-client parity tests using synthetic temporary SQLite DBs and JSONL fixtures."""

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jsonl2md as relay


def _init_antigravity_db(db_path):
    with contextlib.closing(sqlite3.connect(db_path)) as db:
        db.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id text PRIMARY KEY,
                title text NOT NULL DEFAULT '',
                status text NOT NULL DEFAULT '',
                parent_conversation_id text NOT NULL DEFAULT '',
                nesting_depth integer NOT NULL DEFAULT 0,
                workspace_uris text NOT NULL DEFAULT '',
                last_modified_time text NOT NULL DEFAULT '',
                last_user_input_time text NOT NULL DEFAULT '',
                step_count integer NOT NULL DEFAULT 0,
                not_fully_idle integer NOT NULL DEFAULT 0,
                killed integer NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            """
            CREATE TABLE conversations_fts (
                conversation_id text,
                chunk_index integer,
                archived integer
            )
            """
        )
        db.execute(
            """
            CREATE TABLE conversation_parents (
                conversation_id text PRIMARY KEY,
                parent_id text NOT NULL
            )
            """
        )
        db.commit()


def _init_opencode_db(db_path):
    with contextlib.closing(sqlite3.connect(db_path)) as db:
        db.execute(
            """
            CREATE TABLE session_v2 (
                id text PRIMARY KEY,
                parent_id text,
                directory text NOT NULL,
                title text,
                time_created integer NOT NULL,
                time_updated integer NOT NULL,
                time_busy integer,
                time_idle integer,
                time_archived integer,
                idle_outcome text
            )
            """
        )
        db.execute(
            """
            CREATE TABLE session_message (
                id text PRIMARY KEY,
                session_id text NOT NULL,
                type text NOT NULL,
                seq integer NOT NULL,
                time_created integer NOT NULL,
                data text NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE session_part (
                message_id text NOT NULL,
                session_id text NOT NULL,
                ordinal integer NOT NULL,
                type text NOT NULL,
                data text NOT NULL
            )
            """
        )
        db.commit()


class FourClientFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="four-client-test-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proj = Path(os.path.realpath(self.root / "project one"))
        self.other = Path(os.path.realpath(self.root / "other"))
        self.proj.mkdir()
        self.other.mkdir()

        self.agy_dir = self.root / "antigravity"
        self.agy_dir.mkdir()
        self.agy_db = self.agy_dir / "conversation_summaries.db"
        _init_antigravity_db(self.agy_db)

        self.oc_db = self.root / "opencode.db"
        _init_opencode_db(self.oc_db)

        self._seed_antigravity()
        self._seed_opencode()

    def _seed_antigravity(self):
        # Note percent-encoded space in workspace URI to verify decoding.
        proj_uri = json.dumps(["file://" + str(self.proj).replace(" ", "%20")])
        other_uri = json.dumps(["file://" + str(self.other)])
        with contextlib.closing(sqlite3.connect(self.agy_db)) as db:
            rows = [
                ("11111111-1111-1111-1111-111111111111", "Shared Title", "CASCADE_RUN_STATUS_RUNNING",
                 "", 0, proj_uri, "2026-12-05 01:30:00.12345+00:00", "2026-12-05 01:25:00+00:00", 12, 1, 0),
                ("22222222-2222-2222-2222-222222222222", "AGY Waiting Parent", "CASCADE_RUN_STATUS_IDLE",
                 "", 0, proj_uri, "2026-12-05 01:20:00+00:00", "2026-12-05 01:15:00+00:00", 6, 1, 0),
                ("33333333-3333-3333-3333-333333333333", "AGY Idle", "CASCADE_RUN_STATUS_IDLE",
                 "", 0, proj_uri, "2026-12-05 01:10:00+00:00", "2026-12-05 01:05:00+00:00", 4, 0, 0),
                ("44444444-4444-4444-4444-444444444444", "AGY Subagent", "CASCADE_RUN_STATUS_RUNNING",
                 "22222222-2222-2222-2222-222222222222", 1, proj_uri, "2026-12-05 01:29:00+00:00", "", 3, 1, 0),
                ("55555555-5555-5555-5555-555555555555", "AGY Archived", "CASCADE_RUN_STATUS_IDLE",
                 "", 0, proj_uri, "2026-12-05 01:00:00+00:00", "", 2, 0, 0),
                ("66666666-6666-6666-6666-666666666666", "AGY Other Project", "CASCADE_RUN_STATUS_IDLE",
                 "", 0, other_uri, "2026-12-05 01:00:00+00:00", "", 2, 0, 0),
                ("77777777-7777-7777-7777-777777777777", "", "CASCADE_RUN_STATUS_IDLE",
                 "", 0, proj_uri, "2026-12-05 01:00:00+00:00", "", 2, 0, 0),
            ]
            db.executemany(
                "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows
            )
            db.execute(
                "INSERT INTO conversations_fts VALUES ('55555555-5555-5555-5555-555555555555', -1, 1)"
            )
            db.execute(
                "INSERT INTO conversations_fts VALUES ('11111111-1111-1111-1111-111111111111', -1, 0)"
            )
            db.commit()

        logs = self.agy_dir / "brain" / "11111111-1111-1111-1111-111111111111" / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        # Write a truncated transcript.jsonl and full transcript_full.jsonl to prove full wins.
        (logs / "transcript.jsonl").write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "content": "TRUNCATED", "truncated_fields": ["content"]}) + "\n"
        )
        full_records = [
            {"type": "SYSTEM_MESSAGE", "step_index": 0, "content": "hidden system"},
            {"type": "USER_INPUT", "step_index": 1, "created_at": "2026-12-05T01:25:00Z",
             "content": "<USER_REQUEST>\nFirst Antigravity ask\n</USER_REQUEST>\n"
                        "<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>\n"
                        "<USER_SETTINGS_CHANGE>mode</USER_SETTINGS_CHANGE>"},
            {"type": "PLANNER_RESPONSE", "step_index": 2, "thinking": "private chain",
             "tool_calls": [{"name": "read_file"}]},
            {"type": "GENERIC", "step_index": 3, "content": "tool stdout"},
            {"type": "PLANNER_RESPONSE", "step_index": 4, "thinking": "more private",
             "content": "\n".join(f"AGY line {i}" for i in range(1, 12))},
            {"type": "PLANNER_RESPONSE", "step_index": 5, "content": "Final AGY summary"},
            {"type": "USER_INPUT", "step_index": 6, "created_at": "2026-12-05T01:28:00Z",
             "content": "<USER_REQUEST>\nSecond Antigravity ask\n</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "step_index": 7, "content": "Second AGY answer"},
        ]
        (logs / "transcript_full.jsonl").write_text(
            "\n".join(json.dumps(r) for r in full_records) + "\n"
        )

    def _seed_opencode(self):
        with contextlib.closing(sqlite3.connect(self.oc_db)) as db:
            rows = [
                ("ses_ocactive1", None, str(self.proj), "Shared Title",
                 1796433600000, 1796434200000, 1796434200000, 1796434100000, None, None),
                ("ses_ocidle002", None, str(self.proj), "OC Idle Task",
                 1796433000000, 1796433500000, 1796433100000, 1796433500000, None, "succeeded"),
                ("ses_occhild03", "ses_ocactive1", str(self.proj), "OC Child",
                 1796433600000, 1796434200000, None, None, None, None),
                ("ses_ocarch004", None, str(self.proj), "OC Archived",
                 1796433600000, 1796434200000, None, None, 1796434300000, None),
                ("ses_ocother05", None, str(self.other), "OC Other Project",
                 1796433600000, 1796434200000, None, None, None, None),
            ]
            db.executemany("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?)", rows)

            messages = [
                ("msg_u1", "ses_ocactive1", "user", 1, 1796433900000,
                 json.dumps({"text": "First OC ask\n<system-update>injected update</system-update>"})),
                ("msg_syn", "ses_ocactive1", "synthetic", 2, 1796433901000,
                 json.dumps({"text": "Instructions from: AGENTS.md"})),
                ("msg_sys", "ses_ocactive1", "system", 3, 1796433902000,
                 json.dumps({"text": "Tool catalog changed"})),
                ("msg_a1", "ses_ocactive1", "assistant", 4, 1796433950000, json.dumps({})),
                ("msg_a2", "ses_ocactive1", "assistant", 5, 1796433960000, json.dumps({})),
                ("msg_idle", "ses_ocactive1", "idle", 6, 1796433970000, json.dumps({"outcome": "succeeded"})),
                ("msg_u2", "ses_ocactive1", "user", 7, 1796434150000,
                 json.dumps({"text": "Second OC ask"})),
                ("msg_a3", "ses_ocactive1", "assistant", 8, 1796434190000, json.dumps({})),
            ]
            db.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?)", messages)

            parts = [
                ("msg_a1", "ses_ocactive1", 0, "reasoning", json.dumps({"type": "reasoning", "text": "secret thought"})),
                ("msg_a1", "ses_ocactive1", 1, "tool", json.dumps({"type": "tool", "name": "bash"})),
                ("msg_a1", "ses_ocactive1", 2, "text", json.dumps({"type": "text", "text": "synthetic part", "synthetic": True})),
                ("msg_a1", "ses_ocactive1", 3, "text",
                 json.dumps({"type": "text", "text": "\n".join(f"OC line {i}" for i in range(1, 12))})),
                ("msg_a2", "ses_ocactive1", 0, "text", json.dumps({"type": "text", "text": "OC follow-up"})),
                ("msg_a3", "ses_ocactive1", 0, "text", json.dumps({"type": "text", "text": "Final OC answer"})),
            ]
            db.executemany("INSERT INTO session_part VALUES (?,?,?,?,?)", parts)
            db.commit()

    @contextlib.contextmanager
    def isolated_env(self):
        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": str(self.agy_dir)}), \
                patch.object(relay, "OPENCODE_DB", str(self.oc_db)):
            yield

    def test_antigravity_listing_filters_and_status(self):
        with self.isolated_env():
            rows = relay.list_antigravity_sessions(str(self.proj))
            self.assertEqual(
                [(r["title"], r["status"]) for r in rows],
                [("Shared Title", "working"), ("AGY Waiting Parent", "working"), ("AGY Idle", "idle")],
            )
            all_rows = relay.list_antigravity_sessions(str(self.proj), all_projects=True)
            self.assertIn("AGY Other Project", [r["title"] for r in all_rows])
            self.assertNotIn("AGY Subagent", [r["title"] for r in all_rows])
            self.assertNotIn("AGY Archived", [r["title"] for r in all_rows])

    def test_antigravity_export_full_tail_and_compact(self):
        out_dir = self.root / "out-agy"
        with self.isolated_env():
            buf = io.StringIO()
            ns = SimpleNamespace(title="Shared Title", all=False, cwd=str(self.proj),
                                 all_projects=False, tail=None, compact=0, out=str(out_dir))
            with contextlib.redirect_stdout(buf):
                relay.cmd_export_antigravity_session(ns)
            md_path = Path(buf.getvalue().strip())
            self.assertTrue(md_path.is_file())
            content = md_path.read_text()
            self.assertIn("First Antigravity ask", content)
            self.assertIn("AGY line 11", content)
            self.assertIn("Final AGY summary", content)
            self.assertNotIn("TRUNCATED", content)
            self.assertNotIn("private chain", content)
            self.assertNotIn("tool stdout", content)
            self.assertNotIn("ADDITIONAL_METADATA", content)
            self.assertNotIn("hidden system", content)

            # --compact merges consecutive assistant messages and elides middle, keeping user turns intact.
            buf_c = io.StringIO()
            ns_c = SimpleNamespace(title="Shared Title", all=False, cwd=str(self.proj),
                                   all_projects=False, tail=10, compact=2, out=str(out_dir))
            with contextlib.redirect_stdout(buf_c):
                relay.cmd_export_antigravity_session(ns_c)
            compact_md = buf_c.getvalue()
            self.assertIn("across 2 messages", compact_md)
            self.assertIn("First Antigravity ask", compact_md)

            # --tail 2 outputs only the last two turns to stdout.
            buf_t = io.StringIO()
            ns_t = SimpleNamespace(title="11111111", all=False, cwd=str(self.proj),
                                   all_projects=False, tail=2, compact=0, out=str(out_dir))
            with contextlib.redirect_stdout(buf_t):
                relay.cmd_export_antigravity_session(ns_t)
            tail_md = buf_t.getvalue()
            self.assertIn("Second Antigravity ask", tail_md)
            self.assertIn("Second AGY answer", tail_md)
            self.assertNotIn("First Antigravity ask", tail_md)

    def test_opencode_listing_filters_and_status(self):
        with self.isolated_env():
            rows = relay.list_opencode_sessions(str(self.proj))
            self.assertEqual(
                [(r["title"], r["status"]) for r in rows],
                [("Shared Title", "working"), ("OC Idle Task", "idle")],
            )
            all_rows = relay.list_opencode_sessions(str(self.proj), all_projects=True)
            self.assertIn("OC Other Project", [r["title"] for r in all_rows])
            self.assertNotIn("OC Child", [r["title"] for r in all_rows])
            self.assertNotIn("OC Archived", [r["title"] for r in all_rows])

    def test_opencode_export_full_tail_and_compact(self):
        out_dir = self.root / "out-oc"
        with self.isolated_env():
            buf = io.StringIO()
            ns = SimpleNamespace(title="Shared Title", all=False, cwd=str(self.proj),
                                 all_projects=False, tail=None, compact=0, out=str(out_dir))
            with contextlib.redirect_stdout(buf):
                relay.cmd_export_opencode_session(ns)
            md_path = Path(buf.getvalue().strip())
            self.assertTrue(md_path.is_file())
            content = md_path.read_text()
            self.assertIn("First OC ask", content)
            self.assertIn("OC line 11", content)
            self.assertIn("Final OC answer", content)
            self.assertNotIn("injected update", content)
            self.assertNotIn("AGENTS.md", content)
            self.assertNotIn("Tool catalog", content)
            self.assertNotIn("secret thought", content)
            self.assertNotIn("synthetic part", content)

            buf_c = io.StringIO()
            ns_c = SimpleNamespace(title="ses_ocactive1", all=False, cwd=str(self.proj),
                                   all_projects=False, tail=10, compact=2, out=str(out_dir))
            with contextlib.redirect_stdout(buf_c):
                relay.cmd_export_opencode_session(ns_c)
            self.assertIn("across 2 messages", buf_c.getvalue())

            buf_t = io.StringIO()
            ns_t = SimpleNamespace(title="Shared Title", all=False, cwd=str(self.proj),
                                   all_projects=False, tail=2, compact=0, out=str(out_dir))
            with contextlib.redirect_stdout(buf_t):
                relay.cmd_export_opencode_session(ns_t)
            tail_md = buf_t.getvalue()
            self.assertIn("Second OC ask", tail_md)
            self.assertIn("Final OC answer", tail_md)
            self.assertNotIn("First OC ask", tail_md)

    def test_board_joins_all_four_runtimes_and_honors_exclude(self):
        with self.isolated_env(), \
                patch.object(relay, "list_sessions", return_value=[
                    {"cliSessionId": "cl-1", "title": "Claude Live", "lastActivityAt": 1796434200000}
                ]), \
                patch.object(relay, "list_codex_sessions", return_value=[
                    {"id": "cx-1", "title": "Codex Task", "recency_at_ms": 1796434200000}
                ]), \
                patch.object(relay, "peer_addresses", return_value={"cl-1": {"name": "Claude Live"}}), \
                patch.object(relay, "live_states", return_value={"cl-1": {"state": "working"}}), \
                patch.object(relay, "opencode_service_url", return_value="http://127.0.0.1:49374"):
            buf = io.StringIO()
            ns = SimpleNamespace(cwd=str(self.proj), exclude=["OC Idle Task", "AGY Idle"], json=True)
            with contextlib.redirect_stdout(buf):
                rc = relay.cmd_board(ns)
            self.assertEqual(rc, 0)
            rows = json.loads(buf.getvalue())
            self.assertEqual(
                [(r["runtime"], r["title"], r["status"]) for r in rows],
                [
                    ("claude", "Claude Live", "working"),
                    ("codex", "Codex Task", "-"),
                    ("opencode", "Shared Title", "working"),
                    ("antigravity", "Shared Title", "working"),
                    ("antigravity", "AGY Waiting Parent", "working"),
                ],
            )
            oc_row = [r for r in rows if r["runtime"] == "opencode"][0]
            agy_row = [r for r in rows if r["runtime"] == "antigravity"][0]
            self.assertEqual(oc_row["reach"], 'send "Shared Title"')
            self.assertIn("no relay route", agy_row["reach"])

    def test_recent_prompts_includes_opencode_and_antigravity(self):
        with self.isolated_env(), \
                patch.object(relay, "list_sessions", return_value=[]), \
                patch.object(relay, "untitled_sessions", return_value=[]):
            buf = io.StringIO()
            ns = SimpleNamespace(cwd=str(self.proj), exclude=[], session=None,
                                 since=None, limit=10, json=True, chars=0)
            with contextlib.redirect_stdout(buf):
                rc = relay.cmd_recent_prompts(ns)
            self.assertEqual(rc, 0)
            prompts = json.loads(buf.getvalue())
            runtimes = {p["runtime"] for p in prompts}
            self.assertEqual(runtimes, {"opencode", "antigravity"})
            texts = [p["text"] for p in prompts]
            self.assertIn("First Antigravity ask", texts)
            self.assertIn("First OC ask", texts)
            self.assertNotIn("injected update", " ".join(texts))

    def test_cross_runtime_collision_requires_kind(self):
        with self.isolated_env(), \
                patch.object(relay, "list_sessions", return_value=[]), \
                patch.object(relay, "list_codex_sessions", return_value=[]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                relay.resolve_any_target("Shared Title", str(self.proj))
            self.assertEqual(caught.exception.code, 1)
            self.assertIn("opencode", err.getvalue())
            self.assertIn("antigravity", err.getvalue())

            oc = relay.resolve_any_target("Shared Title", str(self.proj), kind="opencode")
            self.assertEqual(oc, {"kind": "opencode", "id": "ses_ocactive1", "label": "Shared Title"})

            agy = relay.resolve_any_target("Shared Title", str(self.proj), kind="antigravity")
            self.assertEqual(agy, {
                "kind": "antigravity",
                "id": "11111111-1111-1111-1111-111111111111",
                "label": "Shared Title",
            })


if __name__ == "__main__":
    unittest.main()
