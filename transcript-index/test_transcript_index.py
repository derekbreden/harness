#!/usr/bin/env python3
"""Unit tests for transcript_index.py (isolated temp DB and synthetic fixtures)."""

from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import transcript_index as ti


class TranscriptIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ti-test-")
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "index.db"
        self.enterContext(patch.multiple(
            ti, DEFAULT_DB=self.db_path, CLAUDE_PROJECTS=self.root / "projects",
            CLAUDE_APP_SESSIONS=self.root / "desktop", CODEX_HOME=self.root / "codex",
            ANTIGRAVITY_DIR=self.root / "antigravity", ANTIGRAVITY_CLI_DIR=self.root / "cli",
            AGENT_TRANSCRIPTS=self.root / "cloud", OPENCODE_DB=self.root / "opencode.db",
            LOCAL_MD_SAMPLES=self.root / "samples", SOURCES_CONFIG=self.root / "sources.json",
            LOCAL_SPOKEN_LEXICON=self.root / "spoken_lexicon.json",
        ))

    def tearDown(self):
        self.tmp.cleanup()

    def lookup(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ti.main([*args, "--json"]), 0)
        return json.loads(out.getvalue())

    def write_records(self, path, *records):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")

    def test_hourly_sync_and_lookup_refresh_claude_and_deduplicate_forks(self):
        project = ti.CLAUDE_PROJECTS / "-Users-x-Developer-widget"
        first = {"type": "user", "message": {"content": "cobalt before"},
                 "timestamp": "2026-01-01T01:00:00.123Z"}
        self.write_records(project / "original.jsonl", first)
        with closing(ti.open_db(self.db_path)) as con:
            self.assertEqual(ti.sync_local_index(con)["claude_local"]["indexed"], 1)
        self.write_records(project / "fork.jsonl", first)
        self.write_records(project / "original.jsonl",
                           {"type": "queue-operation", "operation": "enqueue", "content": "cobalt later"})
        self.assertEqual(self.lookup("search", "later", "--indexed-only"), [])
        hits = self.lookup("search", "cobalt", "--project", "widget", "--human-only")
        self.assertEqual(sorted(r["snip"] for r in hits), ["[cobalt] before", "[cobalt] later"])
        self.assertEqual(len(self.lookup("search", "cobalt")), 3)
        self.assertEqual(len(self.lookup("show", "claude:original", "--human-only")["turns"]), 2)
        with closing(ti.open_db(self.db_path)) as con:
            self.assertEqual(ti.sync_local_index(con)["claude_local"]["skipped"], 2)

    def test_lookup_keeps_one_snapshot_when_another_reader_refreshes(self):
        key = "claude:live"
        session = {"session_key": key, "session_id": "live", "runtime": "claude"}
        old, new = self.root / "old", self.root / "new"
        old.write_text("cobalt before\n")
        new.write_text("changed\nagain\n")

        def refresh(path):
            turns = [{"role": "user", "origin": "human", "text": line}
                     for line in path.read_text().splitlines()]
            with writer:
                ti.upsert_session(writer, key, dict(session, raw_path=str(path)), turns)

        # A single hit exhausts the SELECT. Replace its session before the
        # reader can fetch the matching text, turns, offset or total count.
        def replace_after_first_row(cursor, values):
            reader.row_factory = sqlite3.Row
            refresh(new)
            return sqlite3.Row(cursor, values)

        with closing(ti.open_db(self.db_path)) as writer:
            for command, expected in [
                (["search", "cobalt", "--human-only", "--literal", "--indexed-only"], "⟦cobalt⟧ before"),
                (["search", "cobalt", "--runtime", "claude"], "[cobalt] before"),
                (["search", "cobalt", "--case", "--indexed-only"], "[cobalt] before"),
                (["show", key, "--indexed-only"], "cobalt before"),
                (["stats", "--json", "--indexed-only"], '"total_turns": 1'),
                (["drilldown", key, "--seq", "1"], "cobalt before"),
            ]:
                with self.subTest(command=command):
                    refresh(old)
                    reader = ti.open_db(self.db_path)
                    reader.row_factory = replace_after_first_row
                    with patch.object(ti, "open_db", return_value=reader), redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(ti.main(command), 0)
                    self.assertIn(expected, out.getvalue())
                    self.assertEqual(writer.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 2)

    def test_claude_scheduled_and_wrap_up_queue_entries(self):
        p = ti.CLAUDE_PROJECTS / "example" / "live.jsonl"
        self.write_records(p,
            {"type": "queue-operation", "operation": "enqueue", "content": "automated check"},
            {"type": "user", "turnOrigin": "scheduled", "isMeta": True,
             "message": {"content": "automated check"}},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up",
                 "input": {"actions": [{"label": "Next check"}]}}]}},
            {"type": "queue-operation", "operation": "enqueue", "content": "Next check"},
            {"type": "user", "message": {"content": "Next check"}},
            {"type": "queue-operation", "operation": "enqueue", "content": "Real check"})
        self.assertEqual([r["snip"] for r in self.lookup("search", "check", "--human-only")],
                         ["Real [check]"])
        self.assertEqual({r["origin"] for r in self.lookup("search", "check")},
                         {"system", "wrap_up_button", "queue_op"})

    def test_offloaded_user_turn_migration_is_idempotent(self):
        with closing(sqlite3.connect(self.db_path)) as con:
            con.executescript(ti.SCHEMA_SQL)
            con.execute("INSERT INTO sessions(session_key,runtime,session_id,user_chars) "
                        "VALUES('codex:old','codex','old',999)")
            messages = [
                '<heartbeat>tick</heartbeat>', '<agent-message from="job">brief</agent-message>',
                "This session is being continued from a previous conversation that ran out of context.",
                '<send_user_message_question_reply>[{"question":"leak","answer":"teal"}]'
                '</send_user_message_question_reply>',
                '<in-app-browser-context>leak</in-app-browser-context>\n## My request:\nblue',
                '<!-- reply 1 -->\n> leak\n\ngreen', 'You are helping with a real request.',
            ]
            con.executemany("INSERT INTO turns(session_key,seq,role,origin,text,byte_offset) "
                            "VALUES('codex:old',?,'user','human',?,123)",
                            enumerate(messages, 1))
            con.commit()
        for _ in range(2):
            turns = self.lookup("show", "codex:old", "--human-only")["turns"]
            self.assertEqual([t["text"] for t in turns], ["teal", "blue", "green", messages[-1]])
            self.assertTrue(all(t["byte_offset"] == 123 for t in turns))
            self.assertEqual(self.lookup("search", "leak", "--human-only"), [])
            self.assertEqual(len(self.lookup("search", "tick")), 1)
            self.assertEqual(len(self.lookup("search", "teal")), 1)

    def test_codex_discovery_append_and_attachment_only(self):
        ti.CODEX_HOME.mkdir()
        with closing(sqlite3.connect(ti.CODEX_HOME / "state_5.sqlite")) as state:
            state.execute("""CREATE TABLE threads(id, rollout_path, created_at, updated_at, source,
                            cwd, title, name, model, reasoning_effort, git_branch, archived)""")
            state.execute("INSERT INTO threads VALUES('a','',1,2,'vscode','/widget','Test','','','','',0)")
            state.commit()
        with closing(sqlite3.connect(ti.CODEX_HOME / "thread_history_1.sqlite")) as history:
            history.execute("""CREATE TABLE thread_items(thread_id,turn_id,item_type,created_at_ms,
                               item_json,rollout_ordinal)""")
            for seq, text in enumerate((
                "cobalt", "cobalt again", "# Files mentioned by the user:\n\n## delta.jpg: /tmp/delta.jpg\n## My request:\n"
            ), 1):
                item = {"content": [{"type": "text", "text": text}]}
                history.execute("INSERT INTO thread_items VALUES('a',1,'userMessage',123,?,?)",
                                (json.dumps(item), seq))
                history.commit()
                hits = self.lookup("search", "cobalt OR delta", "--human-only", "--project", "widget")
                self.assertEqual(len(hits), seq)
            self.assertEqual(self.lookup("search", "delta")[0]["origin"], "attachment")

    def test_antigravity_identity_on_archive_repair_and_fts_fallback(self):
        root = ti.ANTIGRAVITY_DIR
        cid = "11111111-1111-1111-1111-111111111111"
        full = root / "brain" / cid / ".system_generated" / "logs" / "transcript_full.jsonl"
        short = full.with_name("transcript.jsonl")
        self.write_records(full, {"type": "USER_INPUT", "content": "cobalt full"})
        self.write_records(short, {"type": "USER_INPUT", "content": "cobalt abbreviated"})
        self.assertTrue(ti.index_single_file(full, "antigravity", self.db_path))
        self.assertFalse(ti.index_single_file(short, "antigravity", self.db_path))
        self.assertEqual(len(self.lookup("search", "cobalt", "--human-only")), 1)
        full.unlink()
        with closing(sqlite3.connect(root / "conversation_summaries.db")) as db:
            db.execute("""CREATE TABLE conversation_summaries(conversation_id,title,workspace_uris,
                          parent_conversation_id,nesting_depth,agent_name)""")
            db.executemany("INSERT INTO conversation_summaries VALUES(?,?,'file:///widget',?,?,?)",
                           [(cid, "Archived", "", 0, "self"), ("child", "", cid, 1, "helper"),
                            ("untitled", "", "", 0, "")])
            db.execute("CREATE TABLE conversations_fts(conversation_id,chunk_index,archived,user_body,agent_body)")
            db.executemany("INSERT INTO conversations_fts VALUES(?,0,1,?,'')",
                           [(cid, "cobalt fallback"), ("child", "cobalt delegated"), ("untitled", "cobalt human")])
            db.commit()
        self.assertEqual([h["snip"] for h in self.lookup("search", "cobalt", "--human-only")],
                         ["[cobalt] human"])
        hits = self.lookup("search", "cobalt", "--origin", "agent_brief", "--project", "widget")
        self.assertEqual(sorted(r["snip"] for r in hits), ["[cobalt] delegated", "[cobalt] full"])
        self.assertTrue(all(r["is_subagent"] for r in hits))
        self.assertEqual(len(self.lookup("search", "cobalt", "--no-subagents")), 1)
        self.assertEqual(self.lookup("show", cid)["session"]["title"], "Archived")
        self.write_records(full, {"type": "USER_INPUT", "content": "cobalt updated"})
        self.assertTrue(ti.index_single_file(full, "antigravity", self.db_path, raw_path_override="offloaded.jsonl"))
        self.assertEqual(self.lookup("show", cid, "--indexed-only")["turns"][0]["origin"], "agent_brief")

    def test_cli_inputs_searchable_and_backend_failures_isolated(self):
        cid = "22222222-1111-1111-1111-111111111111"
        self.write_records(ti.ANTIGRAVITY_CLI_DIR / "brain" / cid / ".system_generated" /
                           "logs" / "transcript_full.jsonl", {"type": "USER_INPUT", "content": "indigo"})
        with patch.object(ti, "ingest_codex_sqlite", side_effect=sqlite3.OperationalError("busy")):
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(self.lookup("search", "indigo")[0]["origin"], "cli_input")
            self.assertIn("busy", err.getvalue())
        self.assertEqual(self.lookup("search", "indigo", "--human-only"), [])

    def test_human_only_keeps_cli_input_from_personal_folders(self):
        home = self.root / "home" / "Developer"
        rows = [("a3333333-1111-1111-1111-111111111111", "mine", f"file://{home}", ""),
                ("b3333333-1111-1111-1111-111111111111", "project", f"file://{home}/widget", ""),
                ("c3333333-1111-1111-1111-111111111111", "scratch", "file:///private/tmp/reader-folder", ""),
                ("d3333333-1111-1111-1111-111111111111", "lookalike", f"file://{home}-old/widget", ""),
                ("e3333333-1111-1111-1111-111111111111", "helper", f"file://{home}/widget", "reader")]
        for cid, word, _, _ in rows:
            self.write_records(ti.ANTIGRAVITY_CLI_DIR / "brain" / cid / ".system_generated" / "logs" /
                               "transcript_full.jsonl", {"type": "USER_INPUT", "content": f"indigo {word}"})
        with closing(sqlite3.connect(ti.ANTIGRAVITY_CLI_DIR / "conversation_summaries.db")) as db:
            db.execute("""CREATE TABLE conversation_summaries(conversation_id,title,workspace_uris,
                          parent_conversation_id,nesting_depth,agent_name)""")
            db.executemany("INSERT INTO conversation_summaries VALUES(?,'',?,'',0,?)",
                           [(cid, uri, agent) for cid, _, uri, agent in rows])
            db.commit()
        with patch.object(ti, "PERSONAL_CLI_ROOT", home):
            hits = self.lookup("search", "indigo", "--human-only")
            self.assertEqual(sorted(r["snip"] for r in hits), ["[indigo] mine", "[indigo] project"])
            self.assertEqual({r["origin"] for r in hits}, {"cli_input"})
            self.assertEqual(len(self.lookup("search", "indigo", "--origin", "cli_input")), 4)
            self.assertEqual(len(self.lookup("show", rows[0][0], "--human-only")["turns"]), 1)
            self.assertEqual(self.lookup("show", rows[2][0], "--human-only")["turns"], [])

    def test_human_only_chat_preface_in_an_archived_index(self):
        preface = "[Chat Mode — Intellectual Partner]\nLook for the sharpest answer.\n\n---"
        files = "[Attached: one.jpg, two.jpg]\n\n"
        words = [preface, "sharpest first", files + preface + "\n\nsharpest answer",
                 preface + "\n\nSHARPEST edge", preface + "\n\nindigo"]
        key = "antigravity:archived"
        # Store existing rows directly. There is no local transcript to refresh.
        with closing(ti.open_db(self.db_path)) as db, db:
            db.execute("INSERT INTO sessions(session_key, runtime, session_id, cwd, archived)"
                       " VALUES(?, 'antigravity', 'archived', ?, 1)", (key, str(ti.PERSONAL_CLI_ROOT)))
            db.executemany("INSERT INTO turns(session_key, seq, role, origin, text, byte_offset)"
                           " VALUES(?, ?, 'user', 'cli_input', ?, ?)",
                           [(key, i, text, 100 * i) for i, text in enumerate(words, 1)])

        def find(query, *args):
            return self.lookup("search", query, "--indexed-only", "--human-only", *args)

        for mode in (("--literal",), (), ("--case",)):
            hits = find("sharpest", *mode, "--sort", "newest", "-n", "1")
            self.assertEqual([r["seq"] for r in hits], [4 if not mode else 3])
            self.assertNotIn("Look for", hits[0]["snip"])
            self.assertEqual(find("Partner", *mode), [])
        self.assertEqual([r["seq"] for r in find("sharpest", "--sort", "oldest")], [2, 3, 4])
        full = self.lookup("search", "sharpest", "--indexed-only")
        self.assertEqual([(r["seq"], r["rank"]) for r in find("sharpest")],
                         [(r["seq"], r["rank"]) for r in full if r["seq"] in (2, 3, 4)])
        self.assertEqual(find("indigo NOT Partner")[0]["snip"], "[indigo]")
        self.assertEqual(find("^indigo")[0]["byte_offset"], 500)
        self.assertEqual(find('"sharpest answer"')[0]["snip"], files + "[sharpest answer]")
        self.assertEqual(find("Partner AND indigo"), [])
        self.assertEqual(find(files + "sharpest", "--literal")[0]["seq"], 3)
        shown = self.lookup("show", key, "--human-only", "--indexed-only", "-n", "2")["turns"]
        self.assertEqual([(t["seq"], t["byte_offset"], t["text"]) for t in shown],
                         [(2, 200, words[1]), (3, 300, files + "sharpest answer")])
        self.assertEqual([t["text"] for t in self.lookup("show", key, "--indexed-only")["turns"]], words)
        self.assertEqual(len(self.lookup("search", "Partner", "--indexed-only")), 4)

    def test_human_only_chat_preface_keeps_attachments_examples_and_replies(self):
        preface = "[Chat Mode — Intellectual Partner]\nLook for the sharpest answer.\n---\n\n"
        path = ti.ANTIGRAVITY_CLI_DIR / "log.jsonl"
        examples = ["Mentioned here\n" + preface + "again", "```\n" + preface + "```",
                    "> " + preface + "quoted", preface.split("---")[0] + "incomplete"]
        content = ("<USER_REQUEST>" + preface + "@[Quote] indigo\n---\nkeep this</USER_REQUEST>"
                   "\n<ADDITIONAL_METADATA>\n@[Quote] is a [Text Block]:\nsharpest choice\n"
                   "</ADDITIONAL_METADATA>")
        self.write_records(path, {"type": "USER_INPUT", "content": content,
                                  "media": [{"uri": "file:///sample.jpg"}]},
                           *[{"type": "USER_INPUT", "content": x} for x in examples])
        session, turns = ti.parse_antigravity_jsonl(
            path, "live", {"workspace_uris": ti.PERSONAL_CLI_ROOT.as_uri()})
        with closing(ti.open_db(self.db_path)) as db, db:
            ti.upsert_session(db, session["session_key"], session, turns)
        shown = self.lookup("show", "live", "--human-only", "--indexed-only")["turns"]
        self.assertEqual([t["text"] for t in shown[1:]], examples)
        self.assertEqual(shown[0]["text"], "[Attached: sample.jpg]\n\n@[Quote] indigo\n---\nkeep this")
        reply = "[Attached: sample.jpg]\n\n> sharpest choice\n\nindigo\n---\nkeep this"
        self.assertEqual(shown[0]["reply"], reply)
        self.assertEqual(self.lookup("search", "indigo", "--human-only", "--indexed-only")[0]["reply"], reply)
        self.assertEqual(self.lookup("search", "choice", "--human-only", "--indexed-only"), [])

    def test_claude_midturn_human_attachment_preserves_text_not_reminder(self):
        mid = {"type": "queued_command", "commandMode": "prompt", "humanTurn": True,
               "origin": {"kind": "human"}, "timestamp": "2026-12-24T19:06:04Z",
               "prompt": [{"type": "text", "text": "Both readings.\n\n(The second too"},
                          {"type": "image", "data": "don't copy"}]}
        def record(**kwargs):
            return {"type": "attachment", "attachment": {**mid, **kwargs},
                    "rendered": [{"text": "system reminder"}]}

        path = ti.CLAUDE_PROJECTS / "-Users-x-Developer-widget" / "midturn.jsonl"
        self.write_records(path, record(), record(humanTurn=False), record(origin={"kind": "peer"}),
                           record(type="task_notification"), record(commandMode="other"),
                           {"type": "queue-operation", "operation": "enqueue", "content": "More."},
                           record(prompt="More."), {"type": "attachment", "attachment": None})
        _, turns = ti.parse_claude_jsonl(path)
        self.assertEqual([(t["origin"], t["text"]) for t in turns],
                         [("human", "Both readings.\n\n(The second too"), ("queue_op", "More.")])
        self.assertTrue(turns[0]["timestamp"].startswith("2026-12-24T19:06:04"))
        self.assertEqual(len(self.lookup("search", "readings", "--human-only")), 1)

    def test_claude_queue_op_wrap_up_subagent_and_tool_ledger(self):
        jsonl = self.root / "11111111-2222-3333-4444-555555555555.jsonl"
        records = [
            {"type": "custom-title", "customTitle": "Bezel Calib"},
            {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-15T10:00:00Z",
             "content": "Check the mandrel wrap count"},
            {"type": "user", "timestamp": "2026-10-15T10:00:01Z", "cwd": "/Users/d/Developer/homesodamachine",
             "gitBranch": "main", "message": {"role": "user", "content": "Check the mandrel wrap count"}},
            {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-15T10:00:05Z",
             "content": "Also keep the bezel flush"},
            {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-15T10:00:06Z",
             "content": "<task-notification>ignore me</task-notification>"},
            {"type": "assistant", "timestamp": "2026-10-15T10:01:00Z", "message": {
                "role": "assistant", "model": "claude-opus-5-5",
                "content": [
                    {"type": "text", "text": "Verified mandrel wraps."},
                    {"type": "tool_use", "name": "Edit", "input": {"file_path": "hardware/mandrel.py"}},
                    {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up",
                     "input": {"actions": [{"label": "Model it", "message": "Model it"}]}},
                ],
            }},
            {"type": "user", "timestamp": "2026-10-15T10:02:00Z",
             "message": {"role": "user", "content": "Model it"}},
        ]
        jsonl.write_text("\n".join(json.dumps(r) for r in records) + "\n")

        session, turns = ti.parse_claude_jsonl(str(jsonl), project_hint="-Users-d-Developer-homesodamachine")
        self.assertEqual(session["title"], "Bezel Calib")
        self.assertEqual(session["project"], "homesodamachine")
        self.assertEqual(session["model"], "claude-opus-5-5")

        # queue-op #1 deduped with following user; queue-op #2 kept; task-notification dropped;
        # wrap-up click tagged wrap_up_button; tool summary captured.
        summary = [(t["role"], t["origin"], t["text"]) for t in turns]
        self.assertEqual(summary, [
            ("user", "queue_op", "Check the mandrel wrap count"),
            ("user", "queue_op", "Also keep the bezel flush"),
            ("assistant", "assistant", "Verified mandrel wraps."),
            ("tool_summary", "tool", "Edit: hardware/mandrel.py\nmcp__ccd_turn__wrap_up"),
            ("user", "wrap_up_button", "Model it"),
        ])
        # Byte offsets match exact lines on disk.
        with open(jsonl, "rb") as fh:
            fh.seek(turns[1]["byte_offset"])
            raw = fh.read(turns[1]["byte_length"]).decode()
            self.assertIn("Also keep the bezel flush", raw)

        # Subagent file keeps isSidechain records and tags first prompt agent_brief.
        sub = self.root / "agent-abc123.jsonl"
        sub.write_text(json.dumps({
            "type": "user", "isSidechain": True, "timestamp": "2026-10-15T10:03:00Z",
            "message": {"role": "user", "content": "Investigate coil clearance"},
        }) + "\n")
        s_sub, t_sub = ti.parse_claude_jsonl(
            str(sub), is_subagent=True, parent_id="11111111-2222-3333-4444-555555555555"
        )
        self.assertTrue(s_sub["is_subagent"])
        self.assertEqual(len(t_sub), 1)
        self.assertEqual(t_sub[0]["origin"], "agent_brief")

        # Index into SQLite + verify FTS5 search & integrity check.
        con = ti.open_db(self.db_path)
        try:
            ti.upsert_session(con, session["session_key"], session, turns)
            ti.upsert_session(con, s_sub["session_key"], s_sub, t_sub)
            con.commit()
            con.execute("INSERT INTO turns_fts(turns_fts) VALUES('integrity-check')")
            con.execute("INSERT INTO sessions_fts(sessions_fts) VALUES('integrity-check')")
            # Human-only excludes wrap_up_button ("Model it")
            hits = con.execute(
                "SELECT t.origin FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid "
                "WHERE turns_fts MATCH 'Model' AND t.role='user' AND t.origin IN ('human','queue_op','attachment')"
            ).fetchall()
            self.assertEqual(hits, [])
            # Normal search finds flush bezel
            hits2 = con.execute(
                "SELECT t.text FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid "
                "WHERE turns_fts MATCH 'bezel'"
            ).fetchall()
            self.assertEqual(len(hits2), 1)
        finally:
            con.close()

    def test_codex_attachment_prompt_and_markdown_and_web_imports(self):
        # Codex attachment prompt preserves My request + filename
        text, origin, reply = ti._clean_codex_user(
            "\n# Files mentioned by the user:\n\n## Shot.png: /tmp/Shot.png\n\n"
            "Distinguish instructions.\n\n## My request:\nFix the flutes."
        )
        self.assertEqual(origin, "attachment")
        self.assertEqual(text, "[Attached: Shot.png]\n\nFix the flutes.")

        # Markdown import
        md = self.root / "MayChat.md"
        md.write_text("---\n# User\n---\nHello Popper\n---\n# Assistant\n---\nHello Derek\n")
        s_md, t_md = ti.parse_markdown_transcript(md, project="may20chats")
        self.assertEqual(len(t_md), 2)
        self.assertEqual(t_md[0]["text"], "Hello Popper")

        # claude.ai & ChatGPT JSON imports
        claude_export = self.root / "claude_web.json"
        claude_export.write_text(json.dumps([{
            "uuid": "web-1", "name": "Epistemology", "created_at": "2025-01-15T00:00:00Z",
            "updated_at": "2025-01-15T01:00:00Z",
            "chat_messages": [
                {"sender": "human", "text": "Julian Jaynes bicameral mind", "created_at": "2025-01-15T00:00:00Z"},
                {"sender": "assistant", "text": "Interesting thesis.", "created_at": "2025-01-15T00:01:00Z"},
            ],
        }]))
        chatgpt_export = self.root / "chatgpt.json"
        chatgpt_export.write_text(json.dumps([{
            "id": "gpt-1", "title": "Short Big Words", "create_time": 1700000000, "update_time": 1700000100,
            "current_node": "n2",
            "mapping": {
                "n1": {"parent": None, "message": {"author": {"role": "user"}, "create_time": 1700000000,
                                                   "content": {"parts": ["Picture book for Elliott"]}}},
                "n2": {"parent": "n1", "message": {"author": {"role": "assistant"}, "create_time": 1700000050,
                                                   "content": {"parts": ["Great idea!"]}}},
            },
        }]))

        con = ti.open_db(self.db_path)
        try:
            ti.upsert_session(con, s_md["session_key"], s_md, t_md)
            self.assertEqual(ti.import_web_json(con, claude_export, project="biography"), 1)
            self.assertEqual(ti.import_web_json(con, chatgpt_export, project="biography"), 1)
            con.commit()
            rows = con.execute("SELECT runtime FROM sessions ORDER BY runtime").fetchall()
            self.assertEqual([r[0] for r in rows], ["chatgpt", "claude_web", "markdown"])
        finally:
            con.close()

    def titles(self):
        """Helpers' titles after a sync, once a second sync has nothing left to change."""
        with closing(ti.open_db(self.db_path)) as con:
            self.assertFalse(any(v.get("failed") for v in ti.sync_local_index(con).values()))
            self.assertEqual(ti.sync_local_index(con)["names"], {"changed": 0})
            return dict(con.execute("SELECT session_id, title FROM sessions WHERE is_subagent"))

    def test_job_names_in_plain_words(self):
        for name, plain in {
            "seam_audit": "Seam audit", "ux_review_2": "UX review 2", "ios_flow": "iOS flow",
            "check:wall-fit": "Check: wall fit", "swap2:lid->spout": "Swap 2: lid → spout",
            "read S003": "Read S003", "iOS lid engineer": "iOS lid engineer", "A1: Lid": "A1: Lid",
            "docs/lid.md": "docs/lid.md", " \n": "", None: "",
        }.items():
            self.assertEqual(ti._plain_job(name), plain)

    def test_claude_helpers_are_named_by_job_then_chat(self):
        chat = "11111111-1111-1111-1111-111111111111"
        project = ti.CLAUDE_PROJECTS / "-Users-x-Developer-teapot"
        main, helpers = project / f"{chat}.jsonl", project / chat / "subagents"
        ids = [f"a{n:016x}" for n in range(7)]
        agent = lambda i: f"{chat}/agent-{ids[i]}"
        # A parent's own file ties a name to a helper in its Agent result or its finished note.
        self.write_records(main,
            {"type": "custom-title", "customTitle": "Teapot lid"},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"description": "Measure the spout"}}]}},
            {"type": "user", "toolUseResult": {"agentId": ids[1]},
             "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "42 mm"}]}},
            {"type": "queue-operation", "operation": "enqueue", "content":
             f"<task-notification>\n<task-id>{ids[2]}</task-id>\n<summary>Agent \"Pick a glaze\" finished</summary>"
             "\n</task-notification>"})
        for i, said in enumerate((
            "Read the notes.", "Read the notes.", "Read the notes.", "Read the notes.",
            "Read the notes. LENS: the handle, held by a child's hand and by a large one, full and empty, hot and cold.",
            "[Workflow harness — computed task] Boilerplate.\nThe computed task text follows:\nRead the notes. Fire it.",
        )):
            self.write_records(helpers / f"agent-{ids[i]}.jsonl",
                               {"type": "user", "timestamp": f"2026-01-01T01:00:5{9 - i}Z", "message": {"content": said}},
                               {"type": "assistant", "message": {"content": "Findings sent to the parent agent."}})
        for i in (0, 3):
            (helpers / f"agent-{ids[i]}.meta.json").write_text(json.dumps({"description": "Audit the lid fit"}))
        self.assertEqual(self.titles(), {
            agent(0): "Audit the lid fit (2) · Teapot lid", agent(3): "Audit the lid fit · Teapot lid",
            agent(1): "Measure the spout · Teapot lid", agent(2): "Pick a glaze · Teapot lid",
            agent(4): "LENS: the handle, held by a child's hand and by a large one, full and empty, hot… · Teapot lid",
            agent(5): "Fire it · Teapot lid",
        })
        # A renamed chat renames its helpers, and a name that turns up later still counts.
        self.write_records(main, {"type": "custom-title", "customTitle": "Teapot"})
        (helpers / f"agent-{ids[4]}.meta.json").write_text(json.dumps({"description": "handle_reach"}))
        titles = self.titles()
        self.assertEqual(titles[agent(4)], "Handle reach · Teapot")
        self.assertEqual(titles[agent(1)], "Measure the spout · Teapot")
        # The offload hook parses a helper alone, and an untitled chat's helper goes by its job.
        lone = helpers.parents[1] / "22222222-1111-1111-1111-111111111111" / "subagents" / f"agent-{ids[6]}.jsonl"
        self.write_records(lone, {"type": "user", "message": {"content": "Read the notes."}})
        lone.with_suffix(".meta.json").write_text('{"description": "Paint the knob"}')
        self.assertTrue(ti.index_single_file(lone, "claude", self.db_path))
        self.assertEqual(self.titles()[f"{lone.parts[-3]}/agent-{ids[6]}"], "Paint the knob")

    def test_codex_helpers_are_named_by_their_path(self):
        ti.CODEX_HOME.mkdir()
        spawn = lambda parent, path: json.dumps(
            {"subagent": {"thread_spawn": {"parent_thread_id": parent, "agent_path": path}}})
        with closing(sqlite3.connect(ti.CODEX_HOME / "state_5.sqlite")) as state:
            state.execute("""CREATE TABLE threads(id, rollout_path, created_at, updated_at, source,
                            cwd, title, name, model, reasoning_effort, git_branch, archived)""")
            state.executemany("INSERT INTO threads VALUES(?,'',1,2,?,'/teapot',?,'','','','',0)", [
                ("chat", "vscode", "# Teapot\n\nMeasure everything."), ("lid", spawn("chat", "/root/lid_fit"), ""),
                ("wall", spawn("lid", "/root/lid_fit/wall_ux"), ""), ("lid2", spawn("chat", "/root/lid_fit"), "")])
            state.commit()
        with closing(sqlite3.connect(ti.CODEX_HOME / "thread_history_1.sqlite")) as history:
            history.execute("""CREATE TABLE thread_items(thread_id,turn_id,item_type,created_at_ms,
                               item_json,rollout_ordinal)""")
            history.executemany("INSERT INTO thread_items VALUES(?,1,'agentMessage',?,'{\"text\": \"Waiting for tests.\"}',1)",
                                [("chat", 1000), ("lid", 2000), ("wall", 3000), ("lid2", 4000)])
            history.commit()
        self.assertEqual(self.titles(), {"lid": "Lid fit · Teapot", "lid2": "Lid fit (2) · Teapot",
                                         "wall": "Wall UX · Lid fit · Teapot"})

    def test_antigravity_helpers_are_named_by_role_or_workflow_log(self):
        root = ti.ANTIGRAVITY_DIR
        chat, helper, worker = (f"{n}1111111-1111-1111-1111-111111111111" for n in "123")
        field = lambda number, value: bytes([number << 3 & 127 | 2 | 128, number >> 4, len(value)]) + value
        summary = b"\x08\x96\x01" + field(17, field(8, b"\x0a\x04self" + field(2, b"Spout Engineer") + b"\x20\x01"))
        root.mkdir()
        with closing(sqlite3.connect(root / "conversation_summaries.db")) as db:
            db.execute("""CREATE TABLE conversation_summaries(conversation_id,title,parent_conversation_id,
                          agent_name,raw_summary)""")
            db.executemany("INSERT INTO conversation_summaries VALUES(?,?,?,?,?)", [
                (chat, "Teapot", "", "", b""), (helper, "", chat, "self", summary), (worker, "", "", "self", b"\x8a\x01\x00")])
            db.execute("CREATE TABLE conversations_fts(conversation_id,chunk_index,archived,user_body,agent_body)")
            db.executemany("INSERT INTO conversations_fts VALUES(?,0,0,'Read the notes.','Done.')",
                           [(chat,), (helper,), (worker,)])
            db.commit()
        self.assertEqual(self.titles(), {helper: "Spout Engineer · Teapot", worker: "Read the notes"})
        log = root / "brain" / chat / ".system_generated" / "tasks" / "task-7.log"
        log.parent.mkdir(parents=True)
        log.write_text(f"- [phase] Glaze\n- [agent:self] B1: Glaze Tests: done ({worker}): {{\"status\": \"pass\"}}\n")
        self.assertEqual(self.titles()[worker], "B1: Glaze Tests · Teapot")

    def test_dataless_guard_blocks_parse(self):
        p = self.root / "dummy.jsonl"
        p.write_text("{}\n")
        fake_st = type("S", (), {"st_mode": 0o100644, "st_flags": ti.SF_DATALESS, "st_mtime": 0, "st_size": 3})()
        with patch("os.lstat", return_value=fake_st):
            with self.assertRaises(RuntimeError):
                ti.parse_claude_jsonl(str(p))

    def test_antigravity_synthetic_approval_dropped(self):
        self.assertEqual(
            ti._clean_agy_user(
                "Comments on artifact URI: file:///tmp/plan.md\n\n"
                "The user has approved this document.\n\n<USER_REQUEST>\n\n</USER_REQUEST>"
            ),
            ("", ""),
        )
        self.assertEqual(ti._clean_agy_user("The user has approved this document."), ("", ""))
        text, origin = ti._clean_agy_user("<USER_REQUEST>\nShip it.\n</USER_REQUEST>")
        self.assertEqual((text, origin), ("Ship it.", "human"))

    def test_claude_web_synced_transcripts_and_memories(self):
        sync_root = self.root / "claude-chats"
        tdir = sync_root / "transcripts" / "2026" / "12"
        mdir = sync_root / "memory" / "melange" / "areas"
        tdir.mkdir(parents=True)
        mdir.mkdir(parents=True)

        (tdir / "2026-12-19--card-table--11111111.md").write_text(
            "---\n"
            "uuid: 11111111-2222-3333-4444-555555555555\n"
            'title: "Online Card Table"\n'
            "created_at: 2026-12-19T03:05:39Z\n"
            "updated_at: 2026-12-19T03:10:00Z\n"
            'model: "claude-fable-5-2"\n'
            "archived: false\n"
            "---\n\n"
            "# Online Card Table\n\n"
            "<!-- turn:1 role:user origin:human ts:2026-12-19T03:05:39Z uuid:u1 -->\n"
            "## Derek (2026-12-19 03:05 UTC)\n\n"
            "Let us build a better pitch card table for Sunday games.\n\n"
            "---\n\n"
            "<!-- turn:2 role:assistant origin:assistant ts:2026-12-19T03:06:00Z uuid:a1 -->\n"
            "## Claude (2026-12-19 03:06 UTC)\n\n"
            "Here is a clean architecture for the card table.\n",
            encoding="utf-8",
        )
        mem_file = mdir / "card-table.md"
        mem_file.write_text(
            "---\n"
            "name: online-card-table\n"
            "description: Family Sunday pitch game table\n"
            "---\n"
            "- [stated] Prefers zero-clutter card table UI.\n",
            encoding="utf-8",
        )
        (sync_root / "sync-manifest.json").write_text('{"version": 1}\n', encoding="utf-8")
        ti.SOURCES_CONFIG.write_text(
            json.dumps({"claude_web_dirs": [{"path": str(sync_root), "project": "claude-ai"}]}),
            encoding="utf-8",
        )

        # Lookup-time auto-refresh picks up both chat and memory automatically
        all_hits = self.lookup("search", "card table", "--runtime", "claude_web")
        self.assertEqual(len(all_hits), 3)
        human_hits = self.lookup("search", "card table", "--runtime", "claude_web", "--human-only")
        self.assertEqual(len(human_hits), 1)
        self.assertEqual(human_hits[0]["session_key"], "claude_web:11111111-2222-3333-4444-555555555555")
        mem_hits = self.lookup("search", "zero-clutter", "--origin", "memory")
        self.assertEqual(len(mem_hits), 1)
        self.assertEqual(mem_hits[0]["project"], "claude-memory")

        # Removing a memory file and bumping manifest prunes it from the index
        mem_file.unlink()
        (sync_root / "sync-manifest.json").write_text('{"version": 1, "rev": 2}\n', encoding="utf-8")
        with closing(ti.open_db(self.db_path)) as con:
            ti.ingest_claude_web(con)
        self.assertEqual(self.lookup("search", "zero-clutter", "--origin", "memory", "--indexed-only"), [])

    def printed(self, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ti.main(["search", *args]), code)
        return out.getvalue()

    def test_literal_preserves_marks_and_line_breaks_before_limit(self):
        texts = ["...\n\n( take ((One)) [a_b%*] café", "…\n\n( take One", "... ( take ((one))"]
        self.write_records(ti.CLAUDE_PROJECTS / "example" / "main.jsonl", *[
            {"type": "user", "message": {"content": text}, "timestamp": f"2026-01-0{i}T01:01:00Z"}
            for i, text in enumerate(texts, 1)])
        def find(query, *args):
            return self.lookup("search", query, "--literal", "--human-only", *args)
        for term in ("...\n\n(", "((One))", "[a_b%*]", "afé", "…"):
            self.assertEqual([hit["matched"] for hit in find(term)], [[term]])
        self.assertEqual(find("cafe"), [])
        self.assertEqual(find("One OR one"), [])
        self.assertEqual(find("((One))", "-n", "1")[0]["seq"], 1)
        self.assertEqual([h["seq"] for h in find("...", "--case")], [3, 1])
        self.assertEqual([h["seq"] for h in find("...", "--sort", "oldest")], [1, 3])
        self.assertEqual(find("...", "--since", "2026-01-04"), [])
        self.assertIn("⟦...\n\n(⟧", self.printed("...\n\n(", "--literal"))
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ti.main(["search", "", "--literal"]), 2)

    def test_next_shows_the_reply_a_short_word_answers_and_what_was_said_after(self):
        def said(who, text, minute):
            content = [{"type": "text", "text": text}] if who == "assistant" else text
            return {"type": who, "message": {"role": who, "content": content},
                    "timestamp": f"2026-01-01T01:{minute:02d}:00Z"}
        self.write_records(
            ti.CLAUDE_PROJECTS / "example" / "main.jsonl",
            said("user", "Draw the kettle", 1),
            said("assistant", "First line.\n\nHere is a tall kettle.", 2),
            said("user", "Not quite", 3), said("user", "Not quite", 4),
            said("assistant", "I made it taller.", 5),
            said("user", "I was picturing a teapot", 6))
        args = ("Not quite", "--literal", "--human-only", "--sort", "oldest", "-n", "1")
        row, = self.lookup("search", *args, "--next")
        self.assertEqual(row["before"], "First line.\n\nHere is a tall kettle.")
        self.assertEqual(row["next"], "I was picturing a teapot")
        out = self.printed(*args, "--next")
        self.assertIn("  before: First line. / Here is a tall kettle.\n  next:   I was picturing a teapot\n", out)
        self.assertNotIn("next", self.lookup("search", *args)[0])
        last, = self.lookup("search", "teapot", "--human-only", "--next")
        self.assertEqual((last["before"], last["next"]), ("I made it taller.", ""))
        self.assertEqual(ti._one_line("one two three", 7), "one two …")
        self.assertEqual(ti._one_line("one two three", -5), "… three")

    def test_literal_marks_the_shared_piece_in_context(self):
        text = "refine and addfine\nAdd(a)define. Fine."
        marked = "re⟦fine⟧ and add⟦fine⟧\nAdd(a)de⟦fine⟧. Fine."
        self.assertEqual(ti._literal_snippet(text, "fine"), marked)
        self.assertEqual(ti._literal_snippet("..." * 2 + "\n(" * 2, "\n("),
                         "......⟦\n(⟧⟦\n(⟧")
        self.assertEqual(ti._literal_snippet("a"*66 + "x" + "x"*119 + "yz", "x"),
                         "… " + "a"*65 + "⟦x⟧"*120 + "y …")
        self.assertEqual(ti._literal_snippet("eñe ñ eñe", "eñe"), "⟦eñe⟧ ñ ⟦eñe⟧")

    def test_literal_reply_keeps_the_other_speakers_words_unmarked(self):
        msg = self.annotated([
            {"text": "fine\nrefine", "annotation": "re-fine de-fine add-fine"},
            {"text": "define", "annotation": "Add(a)define"},
        ])
        path = self.root / "spell.jsonl"
        self.write_records(path, {"type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": msg}]}})
        session, turns = ti.parse_codex_rollout(path)
        with closing(ti.open_db(self.db_path)) as con:
            ti.upsert_session(con, session["session_key"], session, turns)
            con.commit()
        args = ("fine", "--human-only", "--literal", "--indexed-only")
        row, = self.lookup("search", *args)
        self.assertEqual(row["matched"], ["fine"])
        self.assertEqual(row["reply"], "> fine\n> refine\n\nre-fine de-fine add-fine\n\n> define\n\nAdd(a)define")
        self.assertIn("> fine\n> refine\n\nre-⟦fine⟧ de-⟦fine⟧ add-⟦fine⟧\n\n> define\n\nAdd(a)de⟦fine⟧",
                      self.printed(*args))

    @staticmethod
    def annotated(items, body="", header=""):
        return ("# Response annotations:\nClient directions\n<response-annotations>\n"
                + json.dumps(items) + "\n</response-annotations>\n\n" + header
                + "## My request:\n" + body)

    def test_codex_quotes_appear_with_replies_without_becoming_human_search_terms(self):
        message = self.annotated([
            {"id": "foo", "text": "Cobalt\nblue", "annotation": "One."},
            {"id": "bar", "text": "Cobalt\nblue", "annotation": "Two."},
        ], "Last.", "# Files mentioned by the user:\n## a.png: /tmp/a.png\n")
        path = self.root / "mock.jsonl"
        self.write_records(path, *[
            {"type": "response_item", "payload": {"type": "message", "role": "user",
              "content": [{"type": "input_text", "text": text}]}}
            for text in (message, self.annotated([{"text": "Saffron"}]))])
        session, turns = ti.parse_codex_rollout(path)
        with closing(ti.open_db(self.db_path)) as con:
            ti.upsert_session(con, session["session_key"], session, turns)
            con.commit()
        rows = self.lookup("show", "codex:mock", "--human-only", "--indexed-only")["turns"]
        self.assertEqual(rows[0]["text"], "One.\n\nTwo.\n\n[Attached: a.png]\n\nLast.")
        self.assertEqual(rows[0]["origin"], "attachment")
        self.assertEqual(rows[0]["reply"], "> Cobalt\n> blue\n\nOne.\n\n> Cobalt\n> blue\n\nTwo."
                         "\n\n[Attached: a.png]\n\nLast.")
        self.assertEqual((rows[1]["text"], rows[1]["reply"]), ("", "> Saffron"))
        for options in ([], ["--literal"]):
            self.assertEqual(self.lookup("search", "Cobalt", "--human-only", *options), [])
            found = self.lookup("search", "Two", "--human-only", *options)
            self.assertEqual(found[0]["reply"], rows[0]["reply"])
        self.assertIn(rows[0]["reply"], self.printed("Two", "--human-only"))
        self.assertEqual(self.lookup("search", "Client", "--human-only"), [])

    def test_existing_annotations_repair_once_even_without_the_source(self):
        message = self.annotated([{"text": "Janet", "annotation": "Just this thanks"}])
        with closing(sqlite3.connect(self.db_path)) as con:
            con.executescript(ti.SCHEMA_SQL)
            con.execute("PRAGMA user_version = 1")
            con.execute("INSERT INTO sessions(session_key,runtime,session_id,user_chars) "
                        "VALUES('codex:old','codex','old',?)", (len(message),))
            con.execute("INSERT INTO turns(session_key,seq,role,origin,text,byte_offset) "
                        "VALUES('codex:old',3,'user','human',?,99)", (message,))
            con.commit()
        for _ in range(2):
            row = self.lookup("show", "codex:old", "--human-only", "--indexed-only")
            self.assertEqual(row["session"]["user_chars"], len("Just this thanks"))
            self.assertEqual(row["turns"][0]["reply"], "> Janet\n\nJust this thanks")
            self.assertEqual(row["turns"][0]["byte_offset"], 99)
            self.assertEqual(self.lookup("search", "Janet", "--human-only"), [])
            self.assertEqual(len(self.lookup("search", "thanks", "--human-only")), 1)
        for text in (message.replace('{"text"', 'bad'), message.replace('## My request:', ''),
                     message.replace('"Janet"', '42'), 'Example:\n' + message):
            self.assertEqual(ti.codex_request(text), (text, None, False))

    def test_antigravity_quoted_spans_follow_their_own_markers(self):
        body = "Here @[Quote] yes. @[Quote] no."
        content = (f"<USER_REQUEST>{body}</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
                   "header\n@[Quote] is a [Text Block]:\nWall\ncalendar\n"
                   "@[book] is a [File]:\nbook\n@[Quote] is a [Text Block]:\nNotebook\n"
                   "The user has uploaded 1 image(s):\nextra\n</ADDITIONAL_METADATA>")
        path = self.root / "log.jsonl"
        self.write_records(path, {"type": "USER_INPUT", "content": content})
        _, turns = ti.parse_antigravity_jsonl(path)
        self.assertEqual(turns[0]["text"], body)
        self.assertEqual(turns[0]["reply"], "Here\n\n> Wall\n> calendar\n\nyes.\n\n> Notebook\n\nno.")
        for text in (body, content.split("<ADDITIONAL_METADATA>")[0],
                     content.replace("@[Quote] is", "@[missing] is", 1)):
            self.assertEqual(ti.antigravity_request(text, body), (body, None))

    def test_continuation_keeps_the_original_conversation_and_only_the_new_ask(self):
        parent = "12345678-1234-1234-1234-123456789abc"
        prior = (f"[Continuing Antigravity Desktop conversation {parent} from another client.]\n"
                 "Assistant: Print?\nUser: @[Quote] Yes.\n")
        body = prior + "\n---\n\nDerek's new message:\n\nJust one."
        self.assertEqual(ti.antigravity_request(body, body),
                         ("Just one.", f"[Continued from antigravity:{parent}]\n\nJust one."))
        for text in (prior, "Quoting " + body):
            self.assertEqual(ti.antigravity_request(text, text), (text, None))

    def write_cases(self):
        texts = ["my self again", "my selfs and Self", "The Self is big", "SELF loud", "plain indigo"]
        self.write_records(ti.CLAUDE_PROJECTS / "-Users-x-Developer-widget" / "case.jsonl", *[
            {"type": "user", "message": {"content": text}, "timestamp": f"2026-01-0{day}T01:00:00.000Z"}
            for day, text in enumerate(texts, 1)])

    def test_search_says_when_matches_come_in_another_case(self):
        self.write_cases()
        self.assertIn("case: self in 2 turns · Self in 2 · SELF in 1 (--case", self.printed("self"))
        self.assertNotIn("case:", self.printed("indigo"))
        self.assertIn("case: Indigo in 0 turns · indigo in 1 (--case", self.printed("Indigo"))
        with patch.object(ti, "CASE_ROWS", 1):
            self.assertIn("case in the first 1 turns: self in 0 turns · SELF in 1",
                          self.printed("self", "--sort", "newest", "-n", "1"))
        rows = self.lookup("search", "self", "--sort", "newest")
        self.assertEqual([r["matched"] for r in rows], [["SELF"], ["Self"], ["Self", "selfs"], ["self"]])
        self.assertNotIn("turn_id", rows[0])

    def test_case_keeps_the_query_case_before_the_limit(self):
        self.write_cases()
        def snips(query, *args):
            return [r["snip"] for r in self.lookup("search", query, "--case", "--sort", "newest", *args)]
        self.assertEqual(snips("self", "-n", "1"), ["my [selfs] and Self"])
        self.assertEqual(snips("Self"), ["The [Self] is big", "my selfs and [Self]"])
        self.assertEqual(snips('"my self"'), ["[my selfs] and Self", "[my self] again"])
        self.assertEqual(snips("The self"), [])
        self.assertEqual(len(snips("The OR self")), 3)
        self.assertEqual(snips("self-again"), ["my [self] [again]"])
        self.assertIn("passed over 2 turns (SELF in 1 · Self in 1)",
                      self.printed("self", "--case", "--sort", "newest"))
        self.assertIn("passed over 1 turn (indigo in 1)", self.printed("Indigo", "--case", code=1))

    def test_voice_text_bridge_finds_spoken_homophones_and_word_splits(self):
        turns = [
            "Low key, I am surprised",
            "Loki came first in that handle",
            "Please explain the bridge",
            "X ex plain",
        ]
        self.write_records(ti.CLAUDE_PROJECTS / "-Users-x-Developer-widget" / "voice.jsonl", *[
            {"type": "user", "message": {"content": text}, "timestamp": f"2026-12-2{i}T01:00:00Z"}
            for i, text in enumerate(turns, 1)])

        # Searching 'loki' bridges to 'Low key' and reports voice ~ text header + JSON field
        hits = self.lookup("search", "loki", "--human-only", "--sort", "oldest")
        self.assertEqual([h["snip"] for h in hits], [
            "[Low key], I am surprised",
            "[Loki] came first in that handle",
        ])
        self.assertEqual(hits[0].get("voice_bridge"), ["Low key"])
        self.assertIsNone(hits[1].get("voice_bridge"))
        printed = self.printed("loki", "--human-only")
        self.assertIn("voice ~ text: loki ~ Low key in 1 (--exact-words", printed)

        # Reverse direction ('low key' -> 'Loki') and word split ('ex plain' <-> 'explain')
        self.assertEqual(len(self.lookup("search", "low key", "--human-only")), 2)
        self.assertEqual(len(self.lookup("search", '"low key"', "--human-only")), 2)
        self.assertEqual(len(self.lookup("search", "ex plain", "--human-only")), 2)
        self.assertEqual(len(self.lookup("search", "explain", "--human-only")), 2)

        # --exact-words, --case, and --literal keep only the query's own words
        exact = self.lookup("search", "loki", "--human-only", "--exact-words")
        self.assertEqual([h["snip"] for h in exact], ["[Loki] came first in that handle"])
        self.assertEqual(self.lookup("search", "loki", "--human-only", "--case"), [])
        self.assertEqual(len(self.lookup("search", "Loki", "--human-only", "--literal")), 1)

    def test_voice_search_preserves_the_words_around_a_match(self):
        texts = [
            "Low key, I am surprised",
            "Loki, I am surprised",
            "Low prices surprised me. I am missing a key.",
            "I am somewhat surprised by Loki",
            "Low key, I am not surprised",
            "Low key, I can explain myself",
            "Loki, I can ex plain my self",
            "Low key, I can only explain myself",
            "Loki, I I am surprised",
        ]
        self.write_records(ti.CLAUDE_PROJECTS / "-Users-x-Developer-widget" / "phrases.jsonl", *[
            {"type": "user", "message": {"content": text}, "timestamp": f"2026-01-0{i}T01:00:00Z"}
            for i, text in enumerate(texts, 1)])

        def hits(query, *options):
            return self.lookup("search", query, "--human-only", "--sort", "oldest", *options)

        for query in ('"Loki, I am surprised"', '"Low key, I am surprised"'):
            rows = hits(query)
            self.assertEqual([r["seq"] for r in rows], [1, 2])
            self.assertEqual([r["seq"] for r in hits(query, "--exact-words")],
                             [2] if "Loki" in query else [1])
            self.assertEqual([r["seq"] for r in rows if "voice_bridge" in r],
                             [1] if "Loki" in query else [2])
        self.assertEqual([r["seq"] for r in hits('Loki "I am surprised"')], [1, 2, 9])
        self.assertEqual([r["seq"] for r in hits('low key surprised')], [1, 2, 4, 5, 9])
        self.assertEqual([r["seq"] for r in hits('"low key I I am"')], [9])
        rows = hits('"Loki I can explain myself"')
        self.assertEqual([r["seq"] for r in rows], [6, 7])
        self.assertTrue(all("voice_bridge" in r for r in rows))
        self.assertEqual([r["seq"] for r in hits('Loki NOT surprised')], [7])

    def test_local_voice_lexicon_still_accepts_opted_in_entries(self):
        ti.LOCAL_SPOKEN_LEXICON.write_text(json.dumps({"entries": [
            {"search_bridge": True, "spelled_tapped": "bluebell", "heard_asr": ["blue bell"]},
            {"spelled_tapped": "blackbird", "heard_asr": ["black bird"]},
        ]}))
        bridges = ti._load_voice_bridges()
        self.assertIn(("bluebell",), bridges[("blue", "bell")])
        self.assertNotIn(("blackbird",), bridges)


if __name__ == "__main__":
    unittest.main()
