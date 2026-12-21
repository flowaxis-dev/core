from base64 import b64decode
from contextlib import closing
from io import StringIO
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from offline.checkpoint import Journal, Sample
from offline.guard import Clock, DelegatedGuard, LEASE, state
from offline.witness import Witness


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tick = self.enterContext(patch("time.monotonic", return_value=50))
        self.clock = Sample(100)
        self.path = self.root / "journal"
        self.identity = "1"*64
        self.first, self.next = "a"*64, "b"*64
        self.journal = Journal.provision(self.path, self.identity, self.first, self.clock)

    def advance(self):
        return self.journal.advance(self.identity, self.first, self.next, 100)

    def test_restore_all_files_with_independently_retained_tip(self):
        old = self.root / "old"
        shutil.copyfile(self.path, old)
        tip = self.advance()
        restored = Journal(old, self.identity, tip, self.clock)
        with self.assertRaises(ValueError):
            restored.advance(self.identity, self.first, self.next, 100)
        current = Journal(self.path, self.identity, tip, self.clock)
        self.assertEqual(current.advance(self.identity, self.next, self.next, 100), tip)

    def test_stale_writer_and_return_to_old_digest(self):
        other = Journal(self.path, self.identity, self.journal.tip, self.clock)
        self.advance()
        for writer, before, after in ((other, self.next, "c"*64),
                                      (self.journal, self.next, self.first),
                                      (self.journal, self.first, self.next)):
            self.assertRaises(ValueError, writer.advance, self.identity, before, after, 100)

    def test_append_only_and_missing(self):
        self.advance()
        with closing(sqlite3.connect(self.path)) as db:
            for action in ("UPDATE entries SET epoch=1", "DELETE FROM entries",
                           "INSERT OR REPLACE INTO entries SELECT * FROM entries"):
                self.assertRaises(sqlite3.IntegrityError, db.execute, action)
        missing = Journal(self.root / "absent", self.identity, self.journal.tip, self.clock)
        self.assertRaises(ValueError, missing.advance, self.identity, self.next, self.next, 100)
        self.assertFalse(missing.path.exists())

    def test_external_deadline_and_drift(self):
        self.assertRaises(ValueError, Sample, None)
        self.assertRaises(ValueError, self.journal.advance, self.identity, self.first, self.next, 99)
        self.assertRaises(ValueError, self.journal.advance, self.identity, self.first, self.next, 106)
        self.tick.return_value += LEASE
        self.assertRaises(ValueError, self.advance)
        self.tick.return_value = 49
        self.assertRaises(ValueError, self.clock.now)

    def test_external_grant_and_worker_denial(self):
        key = self.root / "clock"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(key)],
                       check=True)
        public = key.with_suffix(".pub").read_text()
        witness = Witness.provision(self.root / "witness", public, 90)
        clock = Clock(witness.identity)
        self.assertRaises(ValueError, self.clock.grant, self.identity, clock.challenge, key)
        with patch("time.time", return_value=102):
            grant = self.clock.grant(witness.identity, clock.challenge, key)
            self.assertEqual(grant["epoch"], 100)
            clock.authorize(100, b64decode(grant["signature"]), public)
            guard = DelegatedGuard(witness.path, witness.identity, None, clock)
            with witness.transaction(False) as db:
                original = state(db)
            for reply in ("", "denied\n"):
                with patch("sys.stdin", StringIO(reply)), patch("sys.stdout", StringIO()):
                    with self.assertRaisesRegex(ValueError, "checkpoint unavailable"):
                        guard.revoke(public)
                with witness.transaction(False) as db:
                    self.assertEqual(state(db), original)
