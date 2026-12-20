#!/usr/bin/env python3
"""Unit tests for claude-chat-sync and extract_text."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_chat_sync as ccs
import extract_text as et


class TestLinearizeAndRender(unittest.TestCase):
    def test_linearize_active_and_alternate_branch(self):
        msgs = [
            {"uuid": "m1", "parent_message_uuid": ccs.ROOT_PARENT_UUID, "index": 0, "sender": "human", "created_at": "2026-01-01T00:00:00Z"},
            {"uuid": "m2a", "parent_message_uuid": "m1", "index": 1, "sender": "assistant", "created_at": "2026-01-01T00:00:05Z"},
            {"uuid": "m2b", "parent_message_uuid": "m1", "index": 2, "sender": "assistant", "created_at": "2026-01-01T00:01:00Z"},
            {"uuid": "m3", "parent_message_uuid": "m2b", "index": 3, "sender": "human", "created_at": "2026-01-01T00:02:00Z"},
        ]
        active, alts = ccs.linearize_messages(msgs, "m3")
        self.assertEqual([m["uuid"] for m in active], ["m1", "m2b", "m3"])
        self.assertEqual([m["uuid"] for m in alts], ["m2a"])

    def test_render_conversation_with_artifacts_attachments_and_ocr(self):
        summary = {
            "uuid": "50e8c3dc-c826-3a4f-b08a-85b6cb84a9e1",
            "name": "Trickster card games",
            "created_at": "2026-12-19T03:05:39Z",
            "updated_at": "2026-12-19T05:20:46Z",
            "model": "claude-fable-5-2",
            "platform": "CLAUDE_AI",
            "is_archived": False,
        }
        detail = {
            **summary,
            "current_leaf_message_uuid": "a1",
            "chat_messages": [
                {
                    "uuid": "u1",
                    "parent_message_uuid": ccs.ROOT_PARENT_UUID,
                    "index": 0,
                    "sender": "human",
                    "created_at": "2026-12-19T03:05:39Z",
                    "content": [{"type": "text", "text": "Check this screenshot and note."}],
                    "attachments": [
                        {"file_name": "paste.txt", "file_type": "txt", "file_size": 12, "extracted_content": "hello pasted"}
                    ],
                    "files": [
                        {"file_uuid": "f-img", "file_name": "shot.png", "file_kind": "image", "media_type": "image/png", "size_bytes": 2048},
                        {"file_uuid": "f-photo", "file_name": "rose.jpg", "file_kind": "image", "media_type": "image/jpeg", "size_bytes": 4096},
                    ],
                },
                {
                    "uuid": "a1",
                    "parent_message_uuid": "u1",
                    "index": 1,
                    "sender": "assistant",
                    "created_at": "2026-12-19T03:06:00Z",
                    "content": [
                        {"type": "thinking", "thinking": "internal secret chain"},
                        {"type": "tool_use", "name": "web_search", "input": {"query": "pitch card game"}},
                        {"type": "tool_use", "name": "artifacts", "input": {
                            "command": "create", "title": "Rules Sheet", "type": "text/markdown",
                            "content": "# Rules\n```code```\nDone"
                        }},
                        {"type": "text", "text": "Here is the summary."},
                    ],
                    "attachments": [],
                    "files": [],
                },
            ],
        }
        extracted = {
            "f-img": {"method": "vision_ocr", "text": "Error: build failed on line 42", "error": None},
            "f-photo": {"method": "vision_ocr_no_text", "text": "", "error": None},
        }
        md, count = ccs.render_conversation_markdown(summary, detail, extracted)
        self.assertEqual(count, 2)
        self.assertIn("uuid: 50e8c3dc-c826-3a4f-b08a-85b6cb84a9e1", md)
        self.assertIn("<!-- turn:1 role:user origin:attachment ts:2026-12-19T03:05:39Z uuid:u1 -->", md)
        self.assertIn("hello pasted", md)
        self.assertIn("Error: build failed on line 42", md)
        self.assertIn("no text detected", md)
        self.assertIn("### Artifact (create): Rules Sheet", md)
        self.assertIn("````markdown", md)  # nested triple backticks safely fenced with 4
        self.assertIn("> [Tool] web_search: pitch card game", md)
        self.assertNotIn("internal secret chain", md)

    def test_workspace_fallback_events(self):
        active = [{"uuid": "u1", "sender": "human", "created_at": "2026-12-16T01:43:35Z"}]
        events = [
            {
                "event_id": "e2",
                "event_type": "assistant",
                "created_at": "2026-12-16T01:43:36Z",
                "payload": {"message": {"content": [{"type": "text", "text": "Weekly limit reached."}]}},
            },
            {
                "event_id": "e1",
                "event_type": "assistant",
                "created_at": "2026-12-16T01:43:30Z",
                "payload": {"message": {"content": [{"type": "text", "text": "Old ignored"}]}},
            },
        ]
        extra = ccs._extract_fallback_assistant_turns(events, active)
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0]["content"][0]["text"], "Weekly limit reached.")

    def test_wiggle_blob_candidate_url(self):
        urls = ccs.candidate_file_urls(
            "org-1",
            {"file_kind": "blob", "file_uuid": "fid-1", "path": "/mnt/user-data/uploads/Notes 1.md"},
            conv_uuid="conv-1",
        )
        self.assertTrue(
            urls[0].endswith("/conversations/conv-1/wiggle/download-file?path=%2Fmnt%2Fuser-data%2Fuploads%2FNotes%201.md")
        )


class TestMemoryAndGitIsolation(unittest.TestCase):
    def test_write_memory_bundle_and_archive_removed_melange(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            manifest = {"melange": {}}
            bundle1 = {
                "memory": {"memory": "**Work**\nEngineer", "controls": ["Rule 1"], "updated_at": "2026-12-20T00:00:00Z"},
                "memory_settings": {"memory_mode": "melange", "enabled_saffron": True},
                "account_profile": {"conversation_preferences": "Be concise."},
                "melange_list": [
                    {"path": "/areas/alpha.md", "version": "v1", "updated_at": "2026-12-20T00:00:00Z", "memory_id": "m1"},
                    {"path": "/people/bob.md", "version": "v1", "updated_at": "2026-12-20T00:00:00Z", "memory_id": "m2"},
                ],
                "melange_contents": {
                    "/areas/alpha.md": {"content": "---\nname: alpha\n---\nAlpha body"},
                    "/people/bob.md": {"content": "---\nname: bob\n---\nBob body"},
                },
                "projects": [
                    {"detail": {"uuid": "p1-uuid", "name": "Test Proj", "description": "Desc", "prompt_template": "Be direct."}, "docs": [], "files": []}
                ],
            }
            r1 = ccs.write_memory_bundle(dest, bundle1, manifest)
            self.assertEqual(r1["melange_total"], 2)
            self.assertTrue((dest / "memory/summary.md").is_file())
            self.assertTrue((dest / "memory/melange/areas/alpha.md").is_file())
            self.assertTrue((dest / "memory/melange/people/bob.md").is_file())
            self.assertTrue((dest / "memory/projects/test-proj--p1.md").is_file())

            # Second sync where /people/bob.md was removed on remote -> archived under _removed/
            bundle2 = {**bundle1, "melange_list": [bundle1["melange_list"][0]], "melange_contents": {}}
            ccs.write_memory_bundle(dest, bundle2, manifest)
            self.assertFalse((dest / "memory/melange/people/bob.md").is_file())
            self.assertTrue((dest / "memory/melange/_removed/people/bob.md").is_file())
            self.assertTrue(manifest["melange"]["/people/bob.md"]["removed_on_remote"])

    def test_git_commit_only_touches_dest_dir(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            (repo / "unrelated.txt").write_text("initial\n")
            subprocess.run(["git", "-C", str(repo), "add", "unrelated.txt"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

            # Stage an unrelated change outside claude-chats
            (repo / "unrelated.txt").write_text("dirty staged\n")
            subprocess.run(["git", "-C", str(repo), "add", "unrelated.txt"], check=True)

            dest = repo / "claude-chats"
            dest.mkdir()
            (dest / "hello.md").write_text("synced\n")

            res = ccs.git_commit_and_push(dest, do_commit=True, do_push=False, summary_line="sync 1 chat(s)")
            self.assertTrue(res["committed"])
            self.assertIsNone(res["error"])

            # Verify HEAD commit ONLY contains claude-chats/hello.md and unrelated.txt remains staged/uncommitted
            committed_files = subprocess.run(
                ["git", "-C", str(repo), "show", "--name-only", "--pretty=format:", "HEAD"],
                capture_output=True, text=True, check=True,
            ).stdout.strip().splitlines()
            self.assertEqual(committed_files, ["claude-chats/hello.md"])
            staged = subprocess.run(
                ["git", "-C", str(repo), "diff", "--cached", "--name-only"],
                capture_output=True, text=True, check=True,
            ).stdout.strip().splitlines()
            self.assertEqual(staged, ["unrelated.txt"])


class TestExtractText(unittest.TestCase):
    def test_utf8_xlsx_pptx_and_binary_extraction(self):
        # 1. Plain UTF-8 text
        r = et.extract_text_from_bytes(b"Hello world\nLine 2", filename="notes.md")
        self.assertEqual(r["method"], "utf8_text")
        self.assertEqual(r["text"], "Hello world\nLine 2")

        # 2. Minimal XLSX zip
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "xl/sharedStrings.xml",
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Item</t></si><si><t>Widget</t></si></sst>',
            )
            zf.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><v>99</v></c></row>'
                '</sheetData></worksheet>',
            )
        rx = et.extract_text_from_bytes(buf.getvalue(), filename="budget.xlsx")
        self.assertEqual(rx["method"], "xlsx_xml")
        self.assertIn("Item\t42", rx["text"])
        self.assertIn("Widget\t99", rx["text"])

        # 3. Minimal PPTX zip
        pbuf = io.BytesIO()
        with zipfile.ZipFile(pbuf, "w") as zf:
            zf.writestr(
                "ppt/slides/slide1.xml",
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Hello Slide One</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
        rp = et.extract_text_from_bytes(pbuf.getvalue(), filename="deck.pptx")
        self.assertEqual(rp["method"], "pptx_xml")
        self.assertIn("Hello Slide One", rp["text"])

        # 4. Unsupported binary
        rb = et.extract_text_from_bytes(b"\x00\x01\x02\x03\x00\xff" * 20, filename="model.stl")
        self.assertEqual(rb["method"], "unsupported_binary")
        self.assertEqual(rb["text"], "")

    def test_extract_cache_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            c = et.ExtractCache(Path(td) / "cache.sqlite")
            try:
                self.assertIsNone(c.get("abc"))
                c.put(
                    "abc",
                    file_name="doc.pdf", file_kind="document", media_type="application/pdf",
                    size_bytes=1234, method="pdftotext", text="Extracted PDF", error=None,
                    extracted_at="2026-12-20T00:00:00Z",
                )
                got = c.get("abc")
                self.assertEqual(got["text"], "Extracted PDF")
                self.assertEqual(got["method"], "pdftotext")
            finally:
                c.close()


if __name__ == "__main__":
    unittest.main()
