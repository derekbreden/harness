#!/usr/bin/env python3
"""Unit tests for notify-derek (isolated temp state and fake SMTP server)."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notify_derek as nd


class FakeSMTP:
    sent_messages = []
    should_fail = False

    def __init__(self, host, port, timeout=20, context=None):
        self.host = host
        self.port = port
        self.logged_in = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def login(self, user, password):
        if FakeSMTP.should_fail:
            raise OSError("network unreachable")
        self.logged_in = (user, password)

    def send_message(self, msg):
        if FakeSMTP.should_fail:
            raise OSError("network unreachable")
        FakeSMTP.sent_messages.append((self.logged_in, msg))


class NotifyDerekTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent_messages = []
        FakeSMTP.should_fail = False
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dedup = self.root / "dedup.json"
        self.outbox = self.root / "outbox.jsonl"
        self.cfg = {
            **nd.DEFAULT_CONFIG,
            "to_email": "user@example.com",
            "from_email": "user@example.com",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_send_and_dedup_throttle_and_clear(self):
        r1 = nd.send_notification(
            self.cfg,
            source="Claude Chat Sync",
            subject="Sign in required",
            action="Open claude.ai in Chrome and sign in.",
            body="Session expired.",
            dedup_key="ccs:auth",
            cooldown_hours=24,
            password="abcd efgh ijkl mnop",
            dedup_path=self.dedup,
            outbox_path=self.outbox,
            smtp_cls=FakeSMTP,
        )
        self.assertEqual(r1["status"], "sent")
        self.assertEqual(len(FakeSMTP.sent_messages), 1)
        _, msg = FakeSMTP.sent_messages[0]
        self.assertEqual(msg["Subject"], "[Mac · Claude Chat Sync] Sign in required")
        self.assertIn("Action needed: Open claude.ai in Chrome and sign in.", msg.get_content())

        # Second call within cooldown is throttled
        r2 = nd.send_notification(
            self.cfg,
            source="Claude Chat Sync",
            subject="Sign in required",
            body="Session expired again.",
            dedup_key="ccs:auth",
            cooldown_hours=24,
            password="secret",
            dedup_path=self.dedup,
            outbox_path=self.outbox,
            smtp_cls=FakeSMTP,
        )
        self.assertEqual(r2["status"], "throttled")
        self.assertEqual(len(FakeSMTP.sent_messages), 1)

        # Clearing key allows immediate resend
        self.assertTrue(nd.clear_dedup_key("ccs:auth", self.dedup))
        r3 = nd.send_notification(
            self.cfg,
            source="Claude Chat Sync",
            subject="Sign in required",
            body="Session expired again.",
            dedup_key="ccs:auth",
            cooldown_hours=24,
            password="secret",
            dedup_path=self.dedup,
            outbox_path=self.outbox,
            smtp_cls=FakeSMTP,
        )
        self.assertEqual(r3["status"], "sent")
        self.assertEqual(len(FakeSMTP.sent_messages), 2)

    def test_offline_queues_deduped_and_flushes_when_online(self):
        FakeSMTP.should_fail = True
        r1 = nd.send_notification(
            self.cfg,
            source="Disk Watch",
            subject="Low disk 12 GiB",
            body="First reading",
            dedup_key="disk:low",
            password="secret",
            dedup_path=self.dedup,
            outbox_path=self.outbox,
            smtp_cls=FakeSMTP,
        )
        r2 = nd.send_notification(
            self.cfg,
            source="Disk Watch",
            subject="Low disk 11 GiB",
            body="Updated reading",
            dedup_key="disk:low",
            password="secret",
            dedup_path=self.dedup,
            outbox_path=self.outbox,
            smtp_cls=FakeSMTP,
        )
        self.assertEqual(r1["status"], "queued")
        self.assertEqual(r2["status"], "queued")
        # Deduped in outbox to latest version
        self.assertEqual(len(nd._load_outbox(self.outbox)), 1)

        FakeSMTP.should_fail = False
        flushed = nd.flush_outbox(
            self.cfg,
            password="secret",
            outbox_path=self.outbox,
            dedup_path=self.dedup,
            smtp_cls=FakeSMTP,
        )
        self.assertEqual(flushed, {"sent": 1, "remaining": 0})
        self.assertEqual(len(FakeSMTP.sent_messages), 1)
        self.assertIn("Low disk 11 GiB", FakeSMTP.sent_messages[0][1]["Subject"])


if __name__ == "__main__":
    unittest.main()
