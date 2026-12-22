import contextlib
import io
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import transcript_offload as off


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        app = base / "app"
        cloud = base / "cloud"
        self.brain = app / "brain"
        self.convs = app / "conversations"
        self.brain.mkdir(parents=True)
        self.convs.mkdir()
        paths = patch.multiple(off, ANTIGRAVITY=app, ANTIGRAVITY_MIRROR=cloud / "brain",
                               ANTIGRAVITY_CONV_MIRROR=cloud / "conversations", ICLOUD=cloud)
        paths.start()
        self.addCleanup(paths.stop)
        self.root, self.child, self.live = [str(uuid4()) for _ in range(3)]
        self.db = sqlite3.connect(app / "conversation_summaries.db")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE conversation_summaries(conversation_id, parent_conversation_id);
            CREATE TABLE conversations_fts(conversation_id, archived);
        """)
        self.db.executemany("INSERT INTO conversation_summaries VALUES (?,?)",
                            [(self.root, None), (self.child, self.root), (self.live, None)])
        self.db.execute("INSERT INTO conversations_fts VALUES (?,1)", (self.root,))
        self.db.commit()
        self.cutoff = time.time() - 86400

    def write(self, path, size=off.MIN_BYTES):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"a" * size)
        os.utime(path, (self.cutoff - 60, self.cutoff - 60))
        return path

    def archive(self, apply=True):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            failures = off.antigravity(SimpleNamespace(apply=apply), self.cutoff, "today")
        self.assertEqual(failures, 0, out.getvalue())
        return out.getvalue()

    def test_archived_child_media_round_trip(self):
        files = [self.write(self.brain / self.child / name) for name in
                 ("scratch/art.webp", "result.pdf", "renders/preview.png", ".system_generated/clip.wav")]
        files.append(self.write(self.convs / (self.child + ".db")))
        keep = [self.write(self.brain / self.child / name)
                for name in (".user_uploaded/input.png", "notes.md")]
        keep.extend(self.write(self.brain / sid / "trial.png") for sid in (self.live, str(uuid4())))
        self.archive(apply=False)
        self.assertFalse(any(f.is_symlink() for f in files))
        self.archive()
        self.assertTrue(all(f.is_symlink() and f.exists() for f in files))
        self.assertFalse(any(f.is_symlink() for f in keep))
        self.db.execute("UPDATE conversations_fts SET archived=0")
        self.db.commit()
        self.archive()
        for f in files:
            self.assertFalse(f.is_symlink())
            self.assertEqual(f.read_bytes(), b"a" * off.MIN_BYTES)

    def test_recent_work_links_and_pending_writes_stay_local(self):
        old = self.write(self.brain / self.root / "image.png")
        (old.parent / "recent.jpg").touch()
        db = self.write(self.convs / (self.child + ".db"))
        self.write(db.with_suffix(".db-wal"))
        outside = self.write(off.ANTIGRAVITY.parent / "elsewhere/image.png")
        (self.brain / self.child).symlink_to(outside.parent)
        self.archive()
        self.assertFalse(any(f.is_symlink() for f in (old, db, outside)))

    def test_restore_existing_links_in_hidden_generated_folders(self):
        path = self.brain / self.live / "scratch/.results/.log"
        path.parent.mkdir(parents=True)
        target = self.write(off.ANTIGRAVITY_MIRROR / path.relative_to(self.brain))
        path.symlink_to(target)
        self.archive()
        self.assertFalse(path.is_symlink())
        self.assertEqual(path.read_bytes(), b"a" * off.MIN_BYTES)

    def test_largest_first_then_resume(self):
        small = self.write(self.brain / self.root / "small.jpg")
        large = self.write(self.brain / self.root / "large.jpg", off.MIN_BYTES * 2)
        with patch.object(off, "ARCHIVE_BATCH", 1):
            self.assertIn("queued", self.archive())
            self.assertTrue(large.is_symlink())
            self.assertFalse(small.is_symlink())
            self.archive()
            self.assertTrue(small.is_symlink())

    def test_failed_link_keeps_original_file(self):
        source = self.write(self.brain / self.root / "image.png")
        with patch("os.symlink", side_effect=OSError), self.assertRaises(OSError):
            off.offload(source, off.ANTIGRAVITY_MIRROR / source.name)
        self.assertEqual(source.read_bytes(), b"a" * off.MIN_BYTES)

    def test_external_symlink_in_scratch_does_not_block_offload(self):
        shot = self.write(self.brain / self.root / "scratch/renders/frame.png")
        live_repo_file = off.ANTIGRAVITY.parent / "live-repo/View.swift"
        live_repo_file.parent.mkdir(parents=True)
        live_repo_file.write_text("// edited moments ago")
        link = self.brain / self.root / "scratch/pkg/Sources/View.swift"
        link.parent.mkdir(parents=True)
        link.symlink_to(live_repo_file)
        os.utime(link, (self.cutoff - 60, self.cutoff - 60), follow_symlinks=False)
        self.archive()
        self.assertTrue(shot.is_symlink() and shot.exists())
        self.assertTrue(link.is_symlink() and Path(os.readlink(link)) == live_repo_file)

    def test_resident_walk_skips_evicted_folders_and_apps(self):
        kept = self.write(off.ICLOUD / "brain" / "kept.png")
        evicted = off.ICLOUD / "brain" / "Notes.rtfd"
        self.write(evicted / "TXT.rtf")
        self.write(off.ICLOUD / "brain" / "Old.app" / "Contents" / "MacOS" / "old")
        with patch.object(off, "dataless", side_effect=lambda p: p == evicted):
            found = dict(off.resident(self.cutoff))
        self.assertEqual(list(found), [kept])


if __name__ == "__main__":
    unittest.main()
