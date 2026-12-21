from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import secrets
import shutil
import sqlite3
import unittest
from unittest.mock import patch

import test_managed_trust as fixtures
from offline import control_recovery
from offline.managed_trust import ManagedTrust


class ControlRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ManagedTrustTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.owner = self.fixture.owner
        self.base = self.fixture.base
        self.controls = self.fixture.trust.paths

    def lose(self, *paths):
        for path in paths:
            path.rename(path.with_name(path.name + "." + secrets.token_hex(4) + ".preserved"))

    def reopen(self):
        return ManagedTrust.open(self.base).recover()

    def test_single_then_double_loss_preserves_history_and_revocation(self):
        self.owner.revoke()
        self.lose(self.controls[0])
        self.assertEqual(self.reopen()[0].sequence, 2)
        self.lose(*self.controls)
        self.owner.receipt = ""
        ManagedTrust.resume(self.base, self.owner, self.fixture.case.journals)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        self.owner.recover(secrets.token_bytes(32))
        self.assertEqual(self.reopen()[0].sequence, 3)
        for path in self.controls:
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM pins").fetchone(), (3,))
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("UPDATE pins SET digest='bad'")

    def test_interrupted_second_install_preserves_first_and_retries(self):
        self.lose(*self.controls)
        publish = control_recovery._publish

        def interrupt(path, *args):
            if path == self.controls[1]:
                raise OSError("power loss")
            publish(path, *args)

        with patch.object(control_recovery, "_publish", interrupt):
            with self.assertRaises(OSError):
                self.reopen()
        first = self.controls[0].read_bytes()
        self.assertFalse(self.controls[1].exists())
        self.assertEqual(self.reopen()[0].sequence, 1)
        self.assertEqual(self.controls[0].read_bytes(), first)

    def test_concurrent_reopen_after_double_loss(self):
        self.lose(*self.controls)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(self.reopen) for _ in range(2)]
            self.assertEqual([r.result()[0].receipt for r in results], [self.owner.receipt]*2)

    def test_pending_intent_survives_loss_of_both_controls(self):
        case = self.fixture.case

        def stop(i, data):
            case.submit(i, data)
            raise TimeoutError()

        self.owner.escrow = replace(case.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.lose(*self.controls)
        self.owner.escrow = case.escrow
        ManagedTrust.resume(self.base, self.owner, case.journals)
        self.assertEqual(self.reopen()[0].sequence, 2)
        self.assertEqual(list(map(len, case.journals())), [2, 2])

    def test_stale_working_pair_cannot_recreate_the_controls(self):
        paths = self.fixture.current()
        saved = self.fixture.case.paths("saved", 2)
        for source, target in zip(paths, saved):
            shutil.copyfile(source, target)
        self.owner.revoke()
        self.lose(*self.controls, *paths)
        for source, target in zip(saved, paths):
            shutil.copyfile(source, target)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            self.reopen()
        self.assertFalse(any(p.exists() for p in self.controls))

    def test_root_rollback_and_profile_downgrade_block_repair(self):
        root = self.base/"root"
        old = self.base/"old"
        shutil.copyfile(root, old)
        self.owner.revoke()
        self.lose(root)
        shutil.copyfile(old, root)
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            self.reopen()
        root.write_text(self.fixture.trust.root, encoding="ascii")
        with self.assertRaisesRegex(ValueError, "profile"):
            self.reopen()

    def test_no_recovery_from_archives_alone_or_unresolved_journal(self):
        paths = self.fixture.current()
        self.lose(*self.controls)
        self.controls[0].with_name("floor.db-journal").touch()
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.reopen()
        self.controls[0].with_name("floor.db-journal").rename(self.base/"saved-journal")
        self.lose(*paths)
        with self.assertRaisesRegex(ValueError, "missing live recovery evidence"):
            self.reopen()
        self.assertFalse(any(p.exists() for p in self.controls))
