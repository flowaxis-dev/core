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
from offline.witness import Witness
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
        self.witness = Witness.provision(self.path.parent / "independent.sqlite", self.policy["authority"], 90)
        self.policy["witness"] = self.witness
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
            for table in ("observations", "claims"):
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
        self.assertRaises(ValueError, recover, self.path, self.ticket, authority="invalid", now=100, witness=self.witness)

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
            db.execute("INSERT INTO observations VALUES (?,?,?,?)",
                       (self.ticket.slot, self.ticket.message(), self.sig, b"substituted"))
        self.assertRaises(ValueError, recover, other, self.ticket, receiver=12, **self.policy)
        with closing(sqlite3.connect(other)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone(), (0,))

    def test_restored_controller_and_archive(self):
        stale = self.path.with_suffix(".stale")
        stale.write_bytes(self.path.read_bytes())
        policy = dict(self.policy)
        recover(self.path, self.ticket, receiver=12, **self.policy)
        for receiver in (None, 12, 13):
            with self.assertRaisesRegex(ValueError, "diverges"):
                recover(stale, self.ticket, receiver=receiver, **policy)
        self.assertEqual(recover(self.path, self.ticket, **self.policy), (12, 100))

    def test_two_archive_copies_one_winner(self):
        clone = self.path.with_suffix(".clone")
        clone.write_bytes(self.path.read_bytes())

        def claim(path):
            try:
                return recover(path, self.ticket, receiver=12, **self.policy)
            except ValueError as error:
                self.assertIn("diverges", str(error))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(claim, [self.path, clone]), [self.data, None])

    def test_interrupted_claim(self):
        with self.witness.observe(self.ticket, self.policy["authority"], claim=(12, 100)):
            pass
        with self.assertRaisesRegex(ValueError, "diverges"):
            recover(self.path, self.ticket, receiver=13, **self.policy)

    def test_wrong_or_missing_witness(self):
        for witness in (replace(self.witness, identity="other"),
                        replace(self.witness, path=self.path.with_suffix(".absent"))):
            policy = dict(self.policy, witness=witness)
            self.assertRaises(ValueError, recover, self.path, self.ticket, receiver=12, **policy)
        self.assertIsNone(recover(self.path, self.ticket, **self.policy))

    def test_rotation_then_revocation(self):
        old = self.policy["authority"]
        key = self.key.parent / "successor"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "successor",
                        "-N", "", "-f", str(key)], check=True)
        new = key.with_suffix(".pub").read_text()
        self.witness.rotate(old, new, 101)
        self.assertRaises(ValueError, self.witness.rotate, old, new, 102)
        self.assertRaises(sqlite3.IntegrityError, self.witness.rotate, new, old.strip()+" alias", 102)
        self.assertIsNone(recover(self.path, self.ticket, **dict(self.policy, now=102)))
        prior = replace(self.ticket, run=21)
        for signer, public in ((self.key, old), (key, new)):
            with self.assertRaisesRegex(ValueError, "inactive"):
                retain(self.path, prior, self.data, sign_message(prior.message(), signer, DOMAIN),
                       authority=public, witness=self.witness, now=102)
        next_ticket = replace(prior, issued=101, retain_until=101+WEEK)
        active = dict(self.policy, now=102, authority=new)
        retain(self.path, next_ticket, self.data, sign_message(next_ticket.message(), key, DOMAIN), **active)
        self.witness.revoke(old)
        for receiver in (None, 13):
            with self.assertRaisesRegex(ValueError, "revoked"):
                recover(self.path, self.ticket, receiver=receiver, **dict(self.policy, now=102))
        self.assertEqual(recover(self.path, next_ticket, receiver=22, **active), self.data)
        self.witness.revoke(new)
        with self.assertRaisesRegex(ValueError, "revoked"):
            recover(self.path, next_ticket, **active)
        with closing(sqlite3.connect(self.witness.path)) as db:
            for table in ("revoked", "keys", "spent", "records"):
                self.assertRaises(sqlite3.IntegrityError, db.execute, f"DELETE FROM {table}")
                self.assertRaises(sqlite3.IntegrityError, db.execute,
                                  f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")

    def test_legacy_reader_cannot_open_witnessed_slots(self):
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("SELECT message,signature,payload FROM archive WHERE slot=?", (self.ticket.slot,))

    def test_rotation_keeps_registered_observations_only(self):
        replacement = self.key.parent / "replacement"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "fixture",
                        "-N", "", "-f", str(replacement)], check=True)
        new = replacement.with_suffix(".pub").read_text()
        self.witness.rotate(self.policy["authority"], new, 101)
        self.policy["now"] = 102
        self.assertEqual(recover(self.path, self.ticket, receiver=17, **self.policy), self.data)
        self.witness.revoke(new)
        self.assertRaises(sqlite3.IntegrityError, self.witness.rotate, new, self.policy["authority"], 103)
        late = replace(self.ticket, run=25, issued=102, retain_until=102+WEEK)
        with self.assertRaisesRegex(ValueError, "inactive"):
            retain(self.path, late, self.data, sign_message(late.message(), self.key, DOMAIN), **self.policy)
