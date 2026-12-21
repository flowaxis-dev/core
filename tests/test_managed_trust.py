from contextlib import closing
import secrets
import shutil
import sqlite3
import unittest
from unittest.mock import patch

import test_intent_custody as fixtures
from offline.managed_trust import ManagedTrust


class ManagedTrustTests(unittest.TestCase):
    def setUp(self):
        case = fixtures.IntentCustodyTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.owner = case.owner
        self.base = case.root / "managed"
        self.trust = ManagedTrust.start(self.base, self.owner, case.journals)

    def current(self):
        with closing(sqlite3.connect(self.trust.paths[0])) as db:
            names = db.execute("SELECT east,west FROM routes ORDER BY id DESC LIMIT 1").fetchone()
        return tuple(self.base / slot / name for slot, name in zip(("east", "west"), names))

    def test_automatic_commit_replacement_and_restart(self):
        self.owner.revoke()
        before = self.current()
        before[0].rename(before[0].with_suffix(".lost"))
        self.assertEqual(ManagedTrust.open(self.base).recover()[0].sequence, 2)
        first = self.current()
        self.assertNotEqual(first[0], before[0])
        self.assertEqual(first[1], before[1])
        for path in first:
            path.rename(path.with_suffix(".lost"))
        self.owner.receipt = ""
        ManagedTrust.resume(self.base, self.owner, self.case.journals)
        self.assertTrue(all(p.is_file() and p not in first for p in self.current()))
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        self.owner.recover(secrets.token_bytes(32))
        refs, pair, bad = self.trust.recover()
        self.assertEqual((refs.sequence, refs.receipt, bad), (3, self.owner.receipt, ()))
        self.assertEqual(pair, self.case.journals())

    def test_rollback_of_both_stores_and_replicas_cannot_lower_floor(self):
        original = self.current()
        old = self.case.paths("old", 2)
        for path, saved in zip(original, old):
            shutil.copyfile(path, saved)
        self.owner.revoke()
        for path, saved in zip(original, old):
            path.rename(path.with_suffix(".preserved"))
            shutil.copyfile(saved, path)
        for slot in ("archive-a", "archive-b"):
            d = self.base / slot
            (d / self.owner.receipt).rename(d / "preserved")
            shutil.copyfile(d / self.case.previous, d / self.owner.receipt)
        with self.assertRaisesRegex(ValueError, "protected floor"):
            ManagedTrust.open(self.base).recover()
        self.assertEqual(self.current(), original)

    def test_partial_publication_is_resumed_automatically(self):
        calls = []
        original = self.case.escrow._write_archive

        def interrupt(path, data):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("simulated interruption")
            return original(path, data)

        with patch("offline.intent_custody.Escrow._write_archive", side_effect=interrupt):
            with self.assertRaises(OSError):
                self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "pending"):
            self.trust.recover()
        preserved = calls[0].read_bytes()
        self.owner.receipt = self.case.previous
        trust = ManagedTrust.resume(self.base, self.owner, self.case.journals)
        self.assertEqual(trust.recover()[0].sequence, 2)
        self.assertEqual(calls[0].read_bytes(), preserved)

    def test_recover_interrupted_deposit_with_lost_store(self):
        from dataclasses import replace

        def stop(i, data):
            self.case.submit(i, data)
            raise TimeoutError()

        self.owner.escrow = replace(self.case.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            self.owner.checkpoint()
        path = self.current()[1]
        path.rename(path.with_suffix(".lost"))
        self.owner.escrow = self.case.escrow
        trust = ManagedTrust.resume(self.base, self.owner, self.case.journals)
        self.assertEqual(trust.recover()[0].sequence, 2)
        self.assertEqual(list(map(len, self.case.journals())), [2, 2])

    def test_floor_rollback_and_missing_protector_block_repair(self):
        first, second = self.trust.paths
        old = self.case.root / "old"
        shutil.copyfile(first, old)
        self.owner.revoke()
        path = self.current()[0]
        path.rename(path.with_suffix(".lost"))
        first.rename(first.with_suffix(".preserved"))
        shutil.copyfile(old, first)
        with self.assertRaisesRegex(ValueError, "diverged"):
            self.trust.recover()
        second.rename(second.with_suffix(".lost"))
        with self.assertRaisesRegex(ValueError, "missing live"):
            self.trust.recover()
        self.assertFalse(second.exists())
        self.assertFalse(path.exists())

    def test_automatic_replacement_never_overwrites_untrusted_file(self):
        path = self.current()[0]
        path.rename(path.with_suffix(".preserved"))
        path.write_bytes(b"damaged reference")
        with self.assertRaises(sqlite3.DatabaseError):
            self.owner.checkpoint()
        self.assertEqual(path.read_bytes(), b"damaged reference")

    def test_lost_confirmation_is_idempotent(self):
        original = ManagedTrust.confirm

        def lose_ack(trust, *args):
            original(trust, *args)
            raise TimeoutError()

        with patch.object(ManagedTrust, "confirm", lose_ack):
            with self.assertRaises(TimeoutError):
                self.owner.rotate(self.case.key, secrets.token_bytes(32))
        self.owner.receipt = self.case.previous
        trust = ManagedTrust.resume(self.base, self.owner, self.case.journals)
        self.assertEqual(trust.recover()[0].sequence, 2)
        self.assertEqual(self.owner.checkpoint(), self.case.pin)
        self.assertEqual(list(map(len, self.case.journals())), [2, 2])
