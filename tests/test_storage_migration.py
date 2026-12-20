from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import unittest
from unittest.mock import patch

import test_fenced_host as fixtures
from offline import fenced_host as recovery
from offline import supervisor_custody as custody


class MigrationTests(unittest.TestCase):
    backend = recovery
    setUp = fixtures.FencedHostTests.setUp
    resume = fixtures.FencedHostTests.resume
    lose = fixtures.FencedHostTests.lose

    def migrate(self):
        return recovery.resume(self.base, self.escrow, self.journals, migrate=True)

    def test_planned_move_preserves_revocation_and_retires_source(self):
        self.owner.revoke()
        current = self.migrate()
        self.assertNotEqual(current.path, self.owner.path)
        self.assertEqual(self.resume().receipt, current.receipt)
        self.assertTrue(self.owner.path.exists())
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.resume().checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_directory_and_primary_loss_uses_independent_standby(self):
        expected = self.owner.checkpoint()
        self.lose(self.base, custody.stores(self.base)[0])
        current = self.resume()
        self.assertEqual(current.checkpoint(), expected)
        self.assertFalse(self.base.exists())
        self.assertEqual(self.resume().receipt, current.receipt)

    def test_concurrent_restart_after_standby_loss(self):
        self.lose(custody.stores(self.base)[1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.resume) for _ in range(2)]
            owners = [job.result() for job in jobs]
        self.assertEqual(owners[0].path, owners[1].path)
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_missing_both_cannot_elect_supervisor(self):
        self.lose(*custody.stores(self.base))
        with self.assertRaisesRegex(ValueError, "missing or divergent"):
            self.resume()
        self.assertEqual(list(map(len, self.journals())), [1, 1])

    def test_authority_disagreement_preserved(self):
        with closing(sqlite3.connect(custody.stores(self.base)[1])) as db, db:
            db.execute("UPDATE state SET token='other'")
        with self.assertRaisesRegex(ValueError, "divergent"):
            self.migrate()
        with self.assertRaisesRegex(ValueError, "divergent"):
            self.owner.revoke()

    def test_interrupted_switch_leaves_old_writer_live(self):
        original = custody.activate

        def fail(*args):
            original(*args)
            raise TimeoutError()

        with patch.object(custody, "activate", fail):
            with self.assertRaises(TimeoutError):
                self.migrate()
        self.owner.revoke()
        self.assertEqual(self.resume().receipt, self.owner.receipt)

    def test_interrupted_after_switch_fences_before_deposits(self):
        with patch.object(recovery, "_resume", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.migrate()
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.revoke()
        self.assertEqual(list(map(len, self.journals())), [1, 1])
        self.assertNotEqual(self.resume().path, self.owner.path)
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_migration_after_partial_revocation(self):
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()
        self.owner.escrow = replace(self.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.lose(custody.stores(self.base)[0])
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.resume().checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_previous_route_does_not_revive_retired_authority(self):
        lock = custody.domain(self.base)/"gate"
        saved = lock.read_bytes()
        self.migrate()
        lock.write_bytes(saved)
        with self.assertRaisesRegex(ValueError, "retired"):
            self.resume()
        with self.assertRaisesRegex(ValueError, "retired"):
            self.owner.revoke()

    def test_verified_single_authority_upgrades_once(self):
        primary, standby = custody.stores(self.base)
        lock, east, west = custody.gates(self.base)
        self.lose(standby, east, west, lock)
        with closing(sqlite3.connect(primary)) as db:
            db.execute("PRAGMA user_version=0")
        lock.touch()
        legacy = json.dumps([str(self.base), custody._identity(self.base),
                             custody._identity(lock), custody._identity(primary)])
        with closing(sqlite3.connect(lock)) as db, db:
            db.execute("CREATE TABLE gate(binding TEXT NOT NULL)")
            db.execute("INSERT INTO gate VALUES(?)", (legacy,))
        current = self.resume()
        self.assertNotEqual(self.owner.path, current.path)
        self.assertEqual(current.receipt, self.resume().receipt)
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_unreserved_tail_does_not_cut_over(self):
        first, second = self.journals()
        with self.assertRaisesRegex(ValueError, "unreserved"):
            recovery.resume(self.base, self.escrow, lambda: (first + first, second), migrate=True)
        self.owner.revoke()

    def test_authority_loss_during_rebuild_resumes_exact_reservation(self):
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()

        self.lose(self.host)
        with self.assertRaises(TimeoutError):
            recovery.resume(self.base, replace(self.escrow, submit=stop), self.journals)
        self.lose(custody.stores(self.base)[0])
        current = self.resume()
        self.assertEqual(current.receipt, self.resume().receipt)
        self.assertEqual(list(map(len, self.journals())), [2, 2])
