from concurrent.futures import ThreadPoolExecutor
from threading import Event
from dataclasses import replace
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import test_host_recovery as fixtures
from offline import fenced_host as recovery


class FencedHostTests(unittest.TestCase):
    backend = recovery
    setUp = fixtures.HostRecoveryTests.setUp
    resume = fixtures.HostRecoveryTests.resume

    def lose(self, *paths):
        for path in paths:
            path.rename(self.base.parent / ("lost-" + path.name))

    def test_same_receipt_new_session_fences_writer_and_channel(self):
        owner = self.resume()
        self.assertEqual(owner.receipt, self.owner.receipt)
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.call(None, None, None, "prepare", self.owner.identity)
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.export_trust.reserve(self.owner, "stale")
        self.assertEqual(list(map(len, self.journals())), [1, 1])
        owner.revoke()

    def test_root_then_vault_repair_preserves_receipt(self):
        self.owner.revoke()
        self.lose(self.anchor/"root")
        owner = self.resume()
        self.assertEqual(owner.receipt, self.owner.receipt)
        self.lose(self.vault)
        restored = self.resume()
        self.assertEqual(restored.receipt, owner.receipt)
        with self.assertRaisesRegex(ValueError, "inactive"):
            restored.checkpoint()

    def test_three_domains_lost(self):
        self.owner.revoke()
        self.lose(self.host, self.anchor, self.vault)
        restored = self.resume()
        self.assertEqual(self.resume().receipt, restored.receipt)
        self.assertEqual(list(map(len, self.journals())), [3, 3])
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.resume().checkpoint()

    def test_joint_loss_after_partial_deposit(self):
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()
        self.owner.escrow = replace(self.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.lose(self.host, self.anchor, self.vault)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.resume().checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_coordinated_rollback_of_host_anchor_and_vault(self):
        paths = self.host, self.anchor, self.vault
        for path in paths:
            shutil.copytree(path, self.base.parent/path.name)
        self.owner.revoke()
        self.lose(*paths)
        for path in paths:
            (self.base.parent/path.name).rename(path)
        with self.assertRaisesRegex(ValueError, "stale retained root"):
            self.resume()
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.revoke()

    def test_loss_of_gate_quorum_blocks_restart_and_writes(self):
        self.lose(recovery.custody.domain(self.base), recovery.custody.gates(self.base)[1])
        with self.assertRaisesRegex(ValueError, "missing independent"):
            self.resume()
        with self.assertRaisesRegex(ValueError, "missing independent"):
            self.owner.revoke()
        with self.assertRaisesRegex(ValueError, "missing independent"):
            self.owner.export_trust.reserve(self.owner, "stale")
        self.assertEqual(list(map(len, self.journals())), [1, 1])

    def test_interrupted_vault_install_retries_without_reenrollment(self):
        self.lose(self.vault)
        with patch.object(Path, "rename", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.resume()
        self.assertFalse(self.vault.exists())
        self.assertEqual(self.resume().receipt, self.owner.receipt)

    def test_bad_keeper_history_cannot_rebuild_vault(self):
        self.lose(self.vault)
        with self.assertRaises(ValueError):
            recovery.resume(self.base, self.escrow, lambda: self.journals()[::-1])
        self.assertFalse(self.vault.exists())

    def test_takeover_waits_for_inflight_deposit_and_confirmation(self):
        entered, release = Event(), Event()

        def pause(i, data):
            entered.set()
            if not release.wait(10):
                raise TimeoutError()
            return self.escrow.submit(i, data)

        self.owner.escrow = replace(self.escrow, submit=pause)
        with ThreadPoolExecutor(max_workers=2) as pool:
            write = pool.submit(self.owner.revoke)
            self.assertTrue(entered.wait(10))
            takeover = pool.submit(self.resume)
            try:
                with self.assertRaises(TimeoutError):
                    takeover.result(timeout=0.2)
            finally:
                release.set()
            write.result()
            current = takeover.result()
        self.assertEqual(current.receipt, self.owner.receipt)
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.checkpoint()
        self.assertEqual(list(map(len, self.journals())), [2, 2])
