from contextlib import closing
import secrets
import shutil
import sqlite3
import unittest

import test_intent_custody as fixtures
from offline.export_trust import ExportTrust


class ExportTrustTests(unittest.TestCase):
    def setUp(self):
        case = fixtures.IntentCustodyTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.owner = case.owner
        self.first, self.digest = self.archive("first")
        self.paths = case.paths("trust", 2)
        self.trust = ExportTrust.enroll(self.paths, self.owner, self.first, self.digest)

    def archive(self, name):
        paths = self.case.paths(name, 2)
        digest = self.case.escrow.archive_exports(paths[0], self.case.identity, self.owner.receipt,
                                                   self.case.journals())
        shutil.copyfile(*paths)
        return paths, digest

    def advance(self):
        self.owner.revoke()
        paths, digest = self.archive("second")
        self.trust.confirm(self.owner, paths, digest)
        return paths, digest

    def test_recover_policy_and_pins_without_working_files(self):
        paths, digest = self.advance()
        live = ExportTrust(self.paths, self.trust.root)
        refs, pair, failed = live.recover((self.first[0], paths[1]))
        self.assertEqual(failed, (0,))
        self.assertEqual(pair, self.case.journals())
        self.assertEqual(refs.identity, self.case.identity)
        self.assertEqual(refs.escrow.enrollment, self.case.escrow.enrollment)
        self.assertEqual((refs.sequence, refs.receipt, refs.digest), (2, self.owner.receipt, digest))
        self.trust.confirm(self.owner, paths, digest)

    def test_coordinated_rollback_and_one_stale_live_store(self):
        old = self.case.paths("snapshot", 2)
        for source, path in zip(self.paths, old):
            shutil.copyfile(source, path)
        current, _ = self.advance()
        with self.assertRaisesRegex(ValueError, "stale working"):
            self.trust.recover(self.first, expected=(self.case.previous, self.digest))
        with self.assertRaisesRegex(ValueError, "no verified"):
            self.trust.recover(self.first)
        with self.assertRaisesRegex(ValueError, "diverged"):
            ExportTrust((old[0], self.paths[1]), self.trust.root).recover(current)
        with self.assertRaisesRegex(ValueError, "trusted floor"):
            ExportTrust(old, self.trust.root).recover(self.first, minimum=2)

    def test_pending_commit_blocks_old_recovery_and_next_write(self):
        self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "pending"):
            self.trust.recover(self.first)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.owner.recover(secrets.token_bytes(32))
        paths, digest = self.archive("next")
        with self.assertRaises(ValueError):
            self.trust.confirm(self.owner, (paths[0], self.first[1]), digest)
        with self.assertRaises(ValueError):
            self.trust.recover(self.first)
        self.trust.confirm(self.owner, paths, digest)
        self.assertEqual(self.trust.recover(paths)[0].sequence, 2)

    def test_exact_retry_after_one_keeper_deposit(self):
        from dataclasses import replace

        def stop(i, data):
            self.case.submit(i, data)
            raise TimeoutError()

        self.owner.escrow = replace(self.case.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.owner.escrow = self.case.escrow
        with self.assertRaisesRegex(ValueError, "competing"):
            self.owner.rotate(self.case.key, secrets.token_bytes(32))
        intent = self.trust.pending_intent(self.owner)
        self.owner.reconcile_deposits(self.case.journals(), intent)
        paths, digest = self.archive("retry")
        self.trust.confirm(self.owner, paths, digest)
        with self.assertRaises(ValueError):
            self.trust.pending_intent(self.owner)

    def test_wrong_scope_missing_swapped_and_aliased_stores(self):
        for paths, root in ((self.paths, "wrong"), (self.paths[::-1], self.trust.root),
                            ((self.paths[0], self.case.root/"absent"), self.trust.root),
                            ((self.paths[0], self.paths[0]), self.trust.root)):
            with self.assertRaises(ValueError):
                ExportTrust(paths, root).recover(self.first)
        with self.assertRaises(ValueError):
            self.trust.recover((self.first[0], self.paths[0]))
        with self.assertRaisesRegex(ValueError, "already enrolled"):
            ExportTrust.enroll(self.paths, self.owner, self.first, self.digest)

    def test_second_store_failure_rolls_back_reservation(self):
        with closing(sqlite3.connect(self.paths[1])) as db, db:
            db.execute("CREATE TRIGGER fault BEFORE INSERT ON pending BEGIN SELECT RAISE(ABORT,'fault'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.owner.revoke()
        self.assertEqual(self.trust.recover(self.first)[0].sequence, 1)
        self.assertEqual(list(map(len, self.case.journals())), [1, 1])

    def test_replacement_and_rebuild_keep_trust_binding(self):
        from offline.channel_registry import Registry

        self.owner = self.owner.replace_mirror("east", self.case.paths("fresh", 1)[0])
        copies, digest = self.archive("replaced")
        self.trust.confirm(self.owner, copies, digest)
        refs, pair, _ = self.trust.recover(copies)
        target, *mirrors = self.case.paths("rebuilt")
        self.owner = Registry.rebuild_set(target, refs.identity, refs.receipt, mirrors=mirrors,
                                          escrow=self.case.escrow, journals=pair, export_trust=self.trust)
        with self.assertRaisesRegex(ValueError, "pending"):
            self.trust.recover(copies)
        copies, digest = self.archive("rebuilt_copies")
        self.trust.confirm(self.owner, copies, digest)
        self.assertEqual(self.trust.recover(copies)[0].sequence, 3)
        self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "pending"):
            self.trust.recover(copies)
