from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import shutil
import sqlite3
import unittest
from unittest.mock import patch

import test_fenced_host as fixtures
from offline import fenced_host as recovery
from offline import supervisor_custody as custody


class GateRecoveryTests(unittest.TestCase):
    backend = recovery
    resume = fixtures.FencedHostTests.resume
    lose = fixtures.FencedHostTests.lose

    def setUp(self):
        fixtures.FencedHostTests.setUp(self)
        self.gates = custody.gates(self.base)

    def migrate(self):
        return recovery.resume(self.base, self.escrow, self.journals, migrate=True)

    def test_each_role_recovers_without_new_deposit(self):
        self.owner.revoke()
        for path in self.gates:
            self.lose(path)
            with self.assertRaisesRegex(ValueError, "missing independent"):
                self.owner.revoke()
            previous = self.owner
            self.owner = self.resume()
            with self.assertRaisesRegex(ValueError, "stale writer"):
                previous.checkpoint()
            self.assertTrue(path.is_file())
            with self.assertRaisesRegex(ValueError, "inactive"):
                self.owner.checkpoint()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_loss_after_migration_cannot_choose_old_source(self):
        current = self.migrate()
        self.lose(self.gates[0])
        restored = self.resume()
        self.assertEqual(restored.path, current.path)
        self.assertEqual(restored.receipt, current.receipt)
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.revoke()

    def test_custody_directory_loss_triggers_authority_failover(self):
        self.owner.revoke()
        self.lose(custody.domain(self.base))
        restored = self.resume()
        self.assertNotEqual(self.owner.path, restored.path)
        with self.assertRaisesRegex(ValueError, "inactive"):
            restored.checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_retired_gate_returning_to_original_slot_blocks(self):
        primary = self.gates[0]
        original = self.base.parent/"previous"
        primary.rename(original)
        self.resume()
        self.lose(primary)
        original.rename(primary)
        with self.assertRaisesRegex(ValueError, "retired"):
            self.resume()

    def test_no_vote_over_conflicting_survivors(self):
        primary, east, _ = self.gates
        old = primary.read_bytes()
        self.migrate()
        primary.write_bytes(old)
        self.lose(east)
        with self.assertRaisesRegex(ValueError, "divergent"):
            self.resume()
        self.assertFalse(east.exists())
        self.assertEqual(primary.read_bytes(), old)

    def test_single_gate_cannot_bootstrap_even_with_legacy_shape(self):
        primary, east, west = self.gates
        self.lose(east, west)
        with closing(sqlite3.connect(primary)) as db, db:
            row = json.loads(db.execute("SELECT binding FROM gate").fetchone()[0])
            row[1] = custody._identity(primary)
            db.execute("UPDATE gate SET binding=?", (json.dumps(row),))
        with self.assertRaisesRegex(ValueError, "quorum"):
            self.resume()
        self.assertFalse(east.exists())

    def test_concurrent_recovery_has_one_current_session(self):
        self.lose(self.gates[0])
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.resume) for _ in range(2)]
            owners = [job.result() for job in jobs]
        live = 0
        for owner in owners:
            try:
                owner.checkpoint()
                live += 1
            except ValueError as exc:
                self.assertIn("stale writer", str(exc))
        self.assertEqual(live, 1)
        self.assertEqual(list(map(len, self.journals())), [1, 1])

    def test_interruption_before_publication_is_retryable(self):
        self.lose(self.gates[2])
        with patch.object(custody, "_publish_gate", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.resume()
        self.assertFalse(self.gates[2].exists())
        self.assertEqual(self.resume().receipt, self.owner.receipt)

    def test_orphan_journal_blocks_repair(self):
        path = self.gates[1]
        self.lose(path)
        path.with_name(path.name+"-journal").touch()
        with self.assertRaisesRegex(ValueError, "journal"):
            self.resume()
        self.assertFalse(path.exists())

    def test_copied_peer_is_rejected(self):
        primary, east, _ = self.gates
        self.lose(primary)
        shutil.copyfile(east, primary)
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.resume()

    def test_verified_predecessor_preserves_migrated_route(self):
        owner = self.migrate()
        primary, east, west = self.gates
        self.lose(primary, east, west)
        primary.touch()
        for path in custody.stores(owner.export_trust.base.parent):
            with closing(sqlite3.connect(path)) as db:
                db.execute("PRAGMA user_version=0")
        route = json.loads(custody._binding(self.base, owner.export_trust.base.parent))
        route[1] = custody._identity(primary)
        with closing(sqlite3.connect(primary)) as db, db:
            db.execute("CREATE TABLE gate(binding TEXT NOT NULL)")
            db.execute("INSERT INTO gate VALUES(?)", (json.dumps(route),))
        old = primary.read_bytes()
        self.assertEqual(self.resume().receipt, owner.receipt)
        self.assertTrue(all(path.is_file() for path in self.gates))
        primary.write_bytes(old)
        for path in (east, west):
            path.rename(path.with_suffix(".after-" + path.suffix[1:]))
        with self.assertRaisesRegex(ValueError, "retired legacy"):
            self.resume()
