#!/usr/bin/env python3
"""Unit tests for youtube-watch-sync."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import youtube_watch_sync as yws


def _make_af_item(
    *,
    ts_us: int = 1797971217187454,
    title: str = "Building Reliable AI Agent Workflows",
    verb: str = "Watched",
    url: str = "https://www.youtube.com/watch?v=AbCdEf12345",
    surface: str = "TV",
    duration: str = "11:45",
    channel: str = "Systems Engineering Lab",
    channel_url: str = "https://www.youtube.com/channel/UC0000000000000000000001",
):
    arr = [None] * 33
    arr[3] = [26]
    arr[4] = ts_us
    arr[5] = "TOKEN_SAMPLE_001"
    arr[9] = [title, None, verb, url]
    arr[19] = [[surface]]
    arr[23] = ["https://i.ytimg.com/vi/AbCdEf12345/mqdefault.jpg", duration, 10]
    arr[27] = [[4, "YouTube watch history"]]
    arr[28] = [[26, "YouTube"]]
    arr[32] = [[None, channel, None, channel_url]]
    return arr


class TestParsingAndClassification(unittest.TestCase):
    def test_extract_video_id_variants(self):
        self.assertEqual(yws.extract_video_id("https://www.youtube.com/watch?v=VidWatch001&t=42s"), "VidWatch001")
        self.assertEqual(yws.extract_video_id("https://youtu.be/VidBe000005?si=abc"), "VidBe000005")
        self.assertEqual(yws.extract_video_id("https://www.youtube.com/shorts/VidShort002"), "VidShort002")
        self.assertEqual(yws.extract_video_id("https://m.youtube.com/live/VidLive0003"), "VidLive0003")
        self.assertEqual(
            yws.extract_video_id("https://www.google.com/url?q=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3DVidRedir004"),
            "VidRedir004",
        )
        self.assertEqual(yws.extract_video_id("https://www.youtube.com/channel/UC123"), "")

    def test_parse_af_init_item_and_skip_searches(self):
        watch = yws.parse_af_init_item(_make_af_item())
        self.assertIsNotNone(watch)
        self.assertEqual(watch["video_id"], "AbCdEf12345")
        self.assertEqual(watch["duration"], "11:45")
        self.assertEqual(watch["duration_seconds"], 705)
        self.assertEqual(watch["surface"], ["TV"])
        self.assertEqual(watch["channel"], "Systems Engineering Lab")
        self.assertEqual(watch["watched_at"], "2026-12-22T20:26:57Z")

        search = yws.parse_af_init_item(
            _make_af_item(verb="Searched for", url="https://www.youtube.com/results?search_query=cnc")
        )
        self.assertIsNone(search)

    def test_parse_dom_card_fallback(self):
        card = {
            "date": "20261222",
            "token": "TOK123",
            "href": "https://www.youtube.com/watch?v=AbCdEf12345",
            "title": "CNC Milling Aluminum Parts",
            "chan": "Shop Notes",
            "chanHref": "https://www.youtube.com/channel/UC111",
            "lines": [
                "YouTube",
                "Watched CNC Milling Aluminum Parts",
                "Shop Notes",
                "2:26\u202fPM • Details",
                "14:20",
            ],
        }
        parsed = yws.parse_dom_card(card)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["video_id"], "AbCdEf12345")
        self.assertEqual(parsed["duration_seconds"], 860)
        self.assertEqual(parsed["watched_date_local"], "2026-12-22")

    def test_classifier_precedence_and_edge_cases(self):
        cfg = json.loads(json.dumps(yws.DEFAULT_CONFIG))
        cfg["channel_categories"] = {"Custom Maker Channel": "manufacturing_hardware"}
        cfg["video_categories"] = {"ForceVid001": "science_society_ideas"}

        # Sleep CS lecture must stay sleep_ambient, NOT ai_engineering
        cat, _ = yws.classify_watch_item(
            {"video_id": "v1", "title": "Every Computer Science Concept Explained (For Sleep)", "channel": "Sleepy Ed", "duration_seconds": 10800},
            cfg,
        )
        self.assertEqual(cat, "sleep_ambient")

        # Anime recap with word "Scientist" must stay comfort_gaming_tv
        cat, _ = yws.classify_watch_item(
            {"video_id": "v2", "title": "Hero Reincarnated As Lv 1 Skeleton And Fights Evil Scientist", "channel": "RecapHub", "duration_seconds": 3600},
            cfg,
        )
        self.assertEqual(cat, "comfort_gaming_tv")

        # Sub-60s meme/short clip stays shorts_clips even with tech-ish word
        cat, _ = yws.classify_watch_item(
            {"video_id": "v3", "title": "AI meme joke", "channel": "ShortsGuy", "duration_seconds": 28},
            cfg,
        )
        self.assertEqual(cat, "shorts_clips")

        # 82s substantive AI demo stays ai_engineering
        cat, _ = yws.classify_watch_item(
            {"video_id": "v4", "title": "Persistent 3D World Generator Demo", "channel": "Research Labs", "duration_seconds": 82},
            cfg,
        )
        self.assertEqual(cat, "ai_engineering")

        # Manufacturing & hardware
        cat, _ = yws.classify_watch_item(
            {"video_id": "v5", "title": "How Mechanical Vending Machines Detect Fake Coins", "channel": "MechExplained", "duration_seconds": 616},
            cfg,
        )
        self.assertEqual(cat, "manufacturing_hardware")

        # Science, society & ideas
        cat, _ = yws.classify_watch_item(
            {"video_id": "v6", "title": "The Crisis in String Theory and Quantum Gravity", "channel": "Physics Talks", "duration_seconds": 5400},
            cfg,
        )
        self.assertEqual(cat, "science_society_ideas")

        # Explicit config overrides win
        cat, _ = yws.classify_watch_item(
            {"video_id": "v7", "title": "Random Vlog", "channel": "Custom Maker Channel", "duration_seconds": 600},
            cfg,
        )
        self.assertEqual(cat, "manufacturing_hardware")
        cat, _ = yws.classify_watch_item(
            {"video_id": "ForceVid001", "title": "Super Mario Level", "channel": "Gamer", "duration_seconds": 900},
            cfg,
        )
        self.assertEqual(cat, "science_society_ideas")


class TestTranscriptsAndFormatting(unittest.TestCase):
    def test_parse_timedtext_format3_asr_and_manual(self):
        asr_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<timedtext format="3"><body>'
            '<p t="0" d="1500"><s>Hello</s><s> world.</s></p>'
            '<p t="2000" d="1000"><s>[Music]</s></p>'
            '<p t="3500" d="1500"><s>We&#39;re</s><s> testing captions.</s></p>'
            '</body></timedtext>'
        )
        segs = yws.parse_timedtext_xml(asr_xml)
        self.assertEqual(len(segs), 3)
        formatted = yws.format_transcript_paragraphs(segs)
        self.assertIn("[00:00] Hello world. We're testing captions.", formatted)
        self.assertNotIn("[Music]", formatted)

        legacy_xml = '<transcript><text start="65.2" dur="2.1">Second minute &amp; beyond.</text></transcript>'
        lsegs = yws.parse_timedtext_xml(legacy_xml)
        self.assertEqual(lsegs, [(65.2, "Second minute & beyond.")])

    def test_trim_transcript_preserves_head_and_tail(self):
        paras = [(f"[{i:02d}:00] Paragraph {i} " + ("word " * 40)).strip() for i in range(25)]
        full = "\n\n".join(paras)
        trimmed, was_trimmed = yws.trim_transcript_for_email(full, 1800, local_path="/tmp/t.md")
        self.assertTrue(was_trimmed)
        self.assertIn("[00:00] Paragraph 0", trimmed)
        self.assertIn("[24:00] Paragraph 24", trimmed)
        self.assertIn("omitted to keep email readable", trimmed)
        self.assertIn("/tmp/t.md", trimmed)

        short, was_short_trimmed = yws.trim_transcript_for_email(paras[0], 1800)
        self.assertFalse(was_short_trimmed)
        self.assertEqual(short, paras[0])

    def test_water_filling_budget_keeps_short_full_and_trims_long(self):
        cfg = json.loads(json.dumps(yws.DEFAULT_CONFIG))
        cfg["email"]["to_email"] = "reader@example.com"
        cfg["email"]["max_transcript_chars_per_video"] = 5000
        cfg["email"]["max_email_chars"] = 30000

        short_text = "[00:00] Short concise engineering insight about compiler speed."
        long_text = "\n\n".join(f"[{i:02d}:00] Long lecture block {i} " + ("content " * 50) for i in range(40))
        vids = [
            {
                "video_id": "Short000001",
                "title": "Short Clip",
                "channel": "Dev Channel",
                "category": "ai_engineering",
                "url": "https://www.youtube.com/watch?v=Short000001",
                "duration": "3:00",
                "last_watched_at": "2026-12-22T20:00:00Z",
                "transcript_text": short_text,
                "transcript_abs_path": "/tmp/Short000001.md",
            },
            {
                "video_id": "Long0000002",
                "title": "Two Hour Physics Talk",
                "channel": "Physics Channel",
                "category": "science_society_ideas",
                "url": "https://www.youtube.com/watch?v=Long0000002",
                "duration": "2:00:00",
                "last_watched_at": "2026-12-22T19:00:00Z",
                "transcript_text": long_text,
                "transcript_abs_path": "/tmp/Long0000002.md",
            },
        ]
        msg, stats = yws.build_agent_digest_email(cfg, vids)
        self.assertEqual(stats["full_transcripts"], 1)
        self.assertEqual(stats["trimmed_transcripts"], 1)
        body = msg.get_content()
        self.assertIn(short_text, body)
        self.assertIn("omitted to keep email readable", body)
        self.assertIn("[39:00] Long lecture block 39", body)

    def test_browse_client_handles_disconnected_and_auth_errors(self):
        def fake_disconnected(args, **_):
            return json.dumps({"connected": False, "extension": {"browserConnected": False}, "nextStep": "Open Chrome"})

        client = yws.BrowseYouTubeClient(runner=fake_disconnected)
        with self.assertRaises(yws.DeferredSyncError) as ctx:
            client.ensure_connected()
        self.assertEqual(ctx.exception.reason, "chrome_disconnected")

        calls = []

        def fake_auth_runner(args, **_):
            calls.append(args[0])
            if args[0] == "status":
                return json.dumps({"connected": True, "extension": {"browserConnected": True, "browsers": []}})
            if args[0] == "tabs":
                return json.dumps({"tab": 999})
            if args[0] == "execute":
                return "tab: 999\n" + json.dumps({"auth_error": True, "url": "https://accounts.google.com/ServiceLogin", "snippet": "Sign in"})
            return "{}"

        with self.assertRaises(yws.AuthRequiredError):
            with yws.BrowseYouTubeClient(runner=fake_auth_runner) as c:
                c.fetch_watch_history()
        # Verify tab close ran in __exit__
        self.assertGreaterEqual(calls.count("tabs"), 2)


class TestSyncAndEmailPipeline(unittest.TestCase):
    def test_end_to_end_sync_dedup_fts_and_email_preview_send(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "archive"
            state_dir = Path(td) / "state"
            email_state_path = state_dir / "email-state.json"

            sample_items = [
                yws.parse_af_init_item(
                    _make_af_item(
                        ts_us=1797971217000000,
                        title="Orchestrating Autonomous AI Engineering Agents",
                        url="https://www.youtube.com/watch?v=AiVid000001",
                        channel="Agent Systems",
                        duration="10:15",
                    )
                ),
                yws.parse_af_init_item(
                    _make_af_item(
                        ts_us=1797970000000000,
                        title="Super Mario Maker 2 Troll Level",
                        url="https://www.youtube.com/watch?v=GameVid0002",
                        channel="Mario Streamer",
                        duration="35:00",
                    )
                ),
            ]

            class FakeClient:
                def __init__(self, **_):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    pass

                def fetch_watch_history(self):
                    return sample_items, {"mode": "af_init", "skipped_non_watch": 0}

            fetched_vids = []

            def fake_transcript(vid):
                fetched_vids.append(vid)
                return {
                    "status": "ok",
                    "lang": "en",
                    "kind": "manual",
                    "segments_count": 2,
                    "chars": 110,
                    "text": "[00:00] Autonomous coding agents need tight feedback loops.\n\n[01:00] Deterministic checks beat prompt tweaks.",
                    "meta": {"publish_date": "2026-12-21", "description": "Deep dive on agent orchestration."},
                    "error": None,
                }

            cfg = json.loads(json.dumps(yws.DEFAULT_CONFIG))
            cfg["dest_dir"] = str(dest)
            cfg["git_commit"] = False
            cfg["git_push"] = False
            cfg["transcript_delay_s"] = 0.0
            cfg["email"]["to_email"] = "reader@example.com"
            cfg["email"]["from_email"] = "reader@example.com"
            cfg["email"]["recipients_label"] = "Agent One and Agent Two"
            cfg["email"]["news_domains"] = ["AI as an engineering workforce"]

            r1 = yws.sync_once(
                cfg,
                verbose=False,
                client_factory=FakeClient,
                transcript_fetcher=fake_transcript,
            )
            self.assertEqual(r1["new_watches"], 2)
            self.assertEqual(r1["transcripts_fetched"], 1)
            self.assertEqual(fetched_vids, ["AiVid000001"])
            self.assertTrue((dest / "history.jsonl").is_file())
            self.assertTrue((dest / "index.sqlite").is_file())
            self.assertTrue((dest / "transcripts/AiVid000001.md").is_file())
            self.assertFalse((dest / "transcripts/GameVid0002.md").is_file())

            # Second sync with identical items must dedup watches and NOT re-fetch cached transcript
            r2 = yws.sync_once(
                cfg,
                verbose=False,
                client_factory=FakeClient,
                transcript_fetcher=fake_transcript,
            )
            self.assertEqual(r2["new_watches"], 0)
            self.assertEqual(r2["duplicate_watches"], 2)
            self.assertEqual(r2["transcripts_fetched"], 0)
            self.assertEqual(fetched_vids, ["AiVid000001"])

            # Verify SQLite FTS5 finds transcript content
            conn = sqlite3.connect(str(dest / "index.sqlite"))
            rows = conn.execute(
                "SELECT video_id FROM transcripts_fts WHERE transcripts_fts MATCH 'deterministic'"
            ).fetchall()
            conn.close()
            self.assertEqual(rows, [("AiVid000001",)])

            # Preview writes exact email without mutating email-state.json
            preview = Path(td) / "preview.txt"
            pres = yws.run_email_agents(
                cfg,
                dest_dir=dest,
                email_state_path=email_state_path,
                preview_path=preview,
            )
            self.assertEqual(pres["status"], "preview_written")
            self.assertEqual(pres["video_count"], 1)
            self.assertFalse(email_state_path.exists())
            ptxt = preview.read_text(encoding="utf-8")
            self.assertIn("For Agent One and Agent Two:", ptxt)
            self.assertIn("Orchestrating Autonomous AI Engineering Agents", ptxt)
            self.assertIn("Deterministic checks beat prompt tweaks.", ptxt)
            self.assertNotIn("Super Mario Maker", ptxt)

            # Mock SMTP send records state, then next run skips as empty!
            sent_messages = []

            class FakeSMTP:
                def __init__(self, host, port, timeout=30, context=None):
                    self.host = host
                    self.port = port

                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    pass

                def login(self, user, pwd):
                    self.user = user
                    self.pwd = pwd

                def send_message(self, msg):
                    sent_messages.append(msg)

            sres1 = yws.run_email_agents(
                cfg,
                dest_dir=dest,
                email_state_path=email_state_path,
                password="test-app-password",
                smtp_cls=FakeSMTP,
            )
            self.assertEqual(sres1["status"], "sent")
            self.assertEqual(len(sent_messages), 1)
            self.assertTrue(email_state_path.is_file())

            sres2 = yws.run_email_agents(
                cfg,
                dest_dir=dest,
                email_state_path=email_state_path,
                password="test-app-password",
                smtp_cls=FakeSMTP,
            )
            self.assertEqual(sres2["status"], "skipped_empty")
            self.assertEqual(len(sent_messages), 1)

    def test_git_commit_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            (repo / "unrelated.txt").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "unrelated.txt"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

            # Dirty unrelated file outside dest_dir
            (repo / "unrelated.txt").write_text("dirty\n", encoding="utf-8")
            dest = repo / "youtube"
            dest.mkdir()
            (dest / "history.jsonl").write_text('{"video_id":"x","watched_at":"2026-01-01T00:00:00Z"}\n', encoding="utf-8")

            res = yws.git_commit_and_push(dest, do_commit=True, do_push=False, summary_line="sync 1 watch(es)")
            self.assertTrue(res["committed"])
            # Unrelated file must still be uncommitted!
            st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True)
            self.assertIn(" M unrelated.txt", st.stdout)
            self.assertNotIn("history.jsonl", st.stdout)


if __name__ == "__main__":
    unittest.main()
