from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import unittest

from offline import intent_custody as custody
from offline.channel_registry import Registry


class IntentCustodyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.identity = secrets.token_hex(32)
        self.pin = secrets.token_hex(48)
        self.key = secrets.token_bytes(32)
        self.private = self.paths("sign", 2)
        for key in self.private:
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        self.keys = tuple(key.with_suffix(".pub").read_text().strip() for key in self.private)
        self.escrow = custody.Escrow(self.keys, self.submit)
        self.stores = self.paths("journal", 2)
        for store in self.stores:
            custody.provision(store, self.identity, self.escrow.enrollment)
        path, *mirrors = self.paths("initial")
        self.owner = Registry.provision(path, self.identity, self.key, self.pin,
                                        mirrors=mirrors, escrow=self.escrow)
        self.previous = self.owner.receipt

    def paths(self, name, count=3):
        paths = tuple(self.root / (name + str(i)) / "file" for i in range(count))
        for path in paths:
            path.parent.mkdir()
        return paths

    def submit(self, i, data):
        return custody.deposit(self.stores[i], self.private[i], data)

    def journals(self):
        return tuple(map(custody.read, self.stores))

    def test_joint_loss_requires_both_pinned_signatures(self):
        self.owner.rotate(self.key, secrets.token_bytes(32))
        target = self.root / "new"
        proofs = tuple(j[-1] for j in self.journals())
        args = dict(mirrors=self.owner.mirrors, escrow=self.escrow)
        for bad in ((), proofs[:1], proofs[::-1], (proofs[0], proofs[0]),
                    tuple(j[0] for j in self.journals())):
            with self.assertRaises(ValueError):
                Registry.restore_after_loss(target, self.identity, self.previous, intent=bad, **args)
            self.assertFalse(target.exists())
        new = Registry.restore_after_loss(target, self.identity, self.previous, intent=proofs, **args)
        self.assertEqual(new.receipt, self.owner.receipt)
        self.assertEqual(new.checkpoint(), self.pin)

    def test_no_downgrade_or_duplicated_keeper(self):
        with self.assertRaises(ValueError):
            custody.Escrow(self.keys[:1]*2, self.submit).enrollment
        for policy in (None, custody.Escrow(self.keys[::-1], self.submit)):
            self.owner.escrow = policy
            with self.assertRaises(ValueError):
                self.owner.revoke()
        self.assertEqual(self.owner.checkpoint(), self.pin)

    def test_rebuild_preserves_revocation_and_old_key_history(self):
        self.owner.revoke()
        path, *mirrors = self.paths("fresh")
        new = Registry.rebuild_set(path, self.identity, self.owner.receipt, mirrors=mirrors,
                                   escrow=self.escrow, journals=self.journals())
        self.assertNotEqual(new.receipt, self.owner.receipt)
        with self.assertRaisesRegex(ValueError, "inactive"):
            new.checkpoint()
        with self.assertRaisesRegex(ValueError, "reuse"):
            new.recover(self.key)
        new.recover(secrets.token_bytes(32))
        self.assertEqual(new.checkpoint(), self.pin)
        with self.assertRaises(ValueError):
            self.owner.recover(secrets.token_bytes(32))
        self.assertEqual(len(self.escrow.reconstruct(self.identity, new.receipt, self.journals())), 4)

    def test_reject_incomplete_divergent_or_uncommitted_history(self):
        self.owner.revoke()
        a, b = self.journals()
        path, *mirrors = self.paths("fresh")
        for bad in ((a,), (a, b[:-1]), (a, a), (b, a), (a[:-1], b[:-1]),
                    (a, [b[0], (b[1][0]+b" ", b[1][1])]), (a, b+b)):
            with self.assertRaises(ValueError):
                Registry.rebuild_set(path, self.identity, self.owner.receipt, mirrors=mirrors,
                                     escrow=self.escrow, journals=bad)
            self.assertFalse(path.exists())
        with self.assertRaises(ValueError):
            self.escrow.reconstruct(self.identity, self.previous, (a, b))
        mirrors[1].touch()
        with self.assertRaises(FileExistsError):
            Registry.rebuild_set(path, self.identity, self.owner.receipt, mirrors=mirrors,
                                 escrow=self.escrow, journals=(a, b))
        self.assertFalse(path.exists())

    def test_lost_ack_permits_only_exact_retry(self):
        def interrupted(i, data):
            self.submit(i, data)
            raise TimeoutError()
        self.owner.escrow = custody.Escrow(self.keys, interrupted)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.assertEqual(list(map(len, self.journals())), [2, 1])
        self.owner.escrow = self.escrow
        with self.assertRaises(ValueError):
            self.owner.rotate(self.key, secrets.token_bytes(32))
        self.assertEqual(self.owner.checkpoint(), self.pin)
        self.owner.revoke()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_two_deposits_do_not_prove_local_commit(self):
        with closing(sqlite3.connect(self.owner.path)) as db, db:
            db.execute("CREATE TRIGGER stop BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'fault'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.owner.revoke()
        self.assertEqual(self.owner.checkpoint(), self.pin)
        self.assertEqual(list(map(len, self.journals())), [2, 2])
        with self.assertRaises(ValueError):
            self.escrow.reconstruct(self.identity, self.previous, self.journals())
