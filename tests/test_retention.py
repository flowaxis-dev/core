from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

from offline.retention import DOMAIN, WEEK, Ticket, initialize, recover, retain
from tools.signed_evidence import NAMESPACE, sign_message


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "archive.sqlite"
        initialize(self.path)
        self.key = self.path.parent / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "fixture",
                        "-N", "", "-f", str(self.key)], check=True)
        self.policy = dict(authority=self.key.with_suffix(".pub").read_text(), now=100)
        self.data = b"public fixture"
        self.ticket = Ticket(42, 11, 1, "a"*40, "b"*40, "c"*40, "aws-python",
                             sha256(self.data).hexdigest(), 100, 100 + WEEK)
        self.sig = sign_message(self.ticket.message(), self.key, DOMAIN)
        retain(self.path, self.ticket, self.data, self.sig, **self.policy)

    def test_append_only(self):
        self.assertRaises(FileExistsError, initialize, self.path)
        retry = replace(self.ticket, attempt=2)
        self.assertRaises(sqlite3.IntegrityError, retain, self.path, retry, self.data,
                          sign_message(retry.message(), self.key, DOMAIN), **self.policy)
        recover(self.path, self.ticket, receiver=12, **self.policy)
        with closing(sqlite3.connect(self.path)) as db:
            for table in ("archive", "claims"):
                for query in (f"DELETE FROM {table}", f"UPDATE {table} SET slot='new'",
                              f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}"):
                    self.assertRaises(sqlite3.IntegrityError, db.execute, query)

    def test_separate_deadlines_and_readback(self):
        self.assertIsNone(recover(self.path, self.ticket, **self.policy))
        self.assertRaises(ValueError, recover, self.path, self.ticket, receiver=11, **self.policy)
        self.assertEqual(recover(self.path, self.ticket, receiver=12, **self.policy), self.data)
        self.policy["now"] += 86400
        self.assertRaises(ValueError, recover, self.path, self.ticket, receiver=13, **self.policy)
        self.assertEqual(recover(self.path, self.ticket, **self.policy), (12, 100))
        for now in (99, 100 + WEEK):
            self.policy["now"] = now
            self.assertRaises(ValueError, recover, self.path, self.ticket, **self.policy)

    def test_substitution(self):
        for field in ("head", "executor", "workflow"):
            changed = replace(self.ticket, **{field: "f"*40})
            self.assertRaises(ValueError, recover, self.path, changed, **self.policy)
        wrong = sign_message(self.ticket.message(), self.key, NAMESPACE)
        self.assertRaises(ValueError, retain, self.path, self.ticket, self.data, wrong, **self.policy)
        self.assertRaises(ValueError, retain, self.path, self.ticket, b"changed", self.sig, **self.policy)
        self.assertRaises(ValueError, recover, self.path.with_suffix(".missing"), self.ticket, **self.policy)
        self.assertRaises(ValueError, recover, self.path, self.ticket, authority="invalid", now=100)

    def test_concurrent_claim_and_restart(self):
        def claim(receiver):
            try:
                return recover(self.path, self.ticket, receiver=receiver, **self.policy)
            except sqlite3.IntegrityError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(claim, (12, 13)))
        self.assertCountEqual(outcomes, [self.data, None])
        self.assertIsNone(claim(14))

    def test_untrusted_snapshot(self):
        other = self.path.with_suffix(".copy")
        initialize(other)
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("INSERT INTO archive VALUES (?,?,?,?)",
                       (self.ticket.slot, self.ticket.message(), self.sig, b"substituted"))
        self.assertRaises(ValueError, recover, other, self.ticket, receiver=12, **self.policy)
        with closing(sqlite3.connect(other)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone(), (0,))
