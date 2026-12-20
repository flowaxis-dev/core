from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import secrets
import shutil
import tempfile
import unittest
from unittest.mock import patch

import test_intent_custody as fixtures
from offline import host_recovery as recovery
from offline import intent_custody as custody


class HostRecoveryTests(unittest.TestCase):
    backend = recovery

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.base = root / "deployment"
        self.host = self.base / "host"
        self.anchor = self.base / "anchor"
        self.vault = self.base / "vault"
        keys = (root / "key-a", root / "key-b")
        stores = (root / "keeper-a", root / "keeper-b")
        identity = secrets.token_hex(32)
        self.escrow = custody.Escrow(fixtures.IntentCustodyTests.generate(keys),
                                    lambda i, data: custody.deposit(stores[i], keys[i], data))
        for path in stores:
            custody.provision(path, identity, self.escrow.enrollment)
        self.journals = lambda: tuple(map(custody.read, stores))
        self.owner = self.backend.start(self.base, identity, secrets.token_bytes(32),
                                    secrets.token_hex(48), self.escrow, self.journals)

    def resume(self):
        return self.backend.resume(self.base, self.escrow, self.journals)

    def lose(self):
        self.host.rename(self.base.parent / "retired")

    def test_loss_restart_and_revocation(self):
        self.owner.revoke()
        self.lose()
        owner = self.resume()
        self.assertEqual(self.resume().receipt, owner.receipt)
        self.assertEqual(list(map(len, self.journals())), [3, 3])
        with self.assertRaisesRegex(ValueError, "inactive"):
            owner.checkpoint()
        owner.recover(secrets.token_bytes(32))
        self.assertEqual(self.resume().receipt, owner.receipt)
        self.assertFalse((self.vault / "root").exists())

    def test_simultaneous_restart_after_host_and_control_loss(self):
        pin = self.owner.checkpoint()
        self.lose()
        for path in self.owner.export_trust.paths:
            path.rename(path.with_suffix(".lost"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.resume) for _ in range(2)]
            owners = [job.result() for job in jobs]
        self.assertEqual(owners[0].receipt, owners[1].receipt)
        self.assertEqual(owners[0].checkpoint(), pin)
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_old_vault_cannot_replace_anchor(self):
        saved = self.base.parent / "old"
        shutil.copytree(self.vault, saved)
        self.owner.revoke()
        self.lose()
        self.vault.rename(self.base.parent / "latest")
        saved.rename(self.vault)
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            self.resume()
        self.assertFalse(self.host.exists())

    def test_missing_anchor_cannot_bootstrap_from_vault(self):
        self.lose()
        (self.anchor / "root").rename(self.vault / "root")
        with self.assertRaisesRegex(ValueError, "missing supervisor root"):
            self.resume()
        self.assertFalse(self.host.exists())

    def test_rebuild_interruption_before_install(self):
        self.lose()
        with patch.object(Path, "rename", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.resume()
        self.assertFalse(self.host.exists())
        self.resume()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_partial_rebuild_deposit(self):
        self.lose()
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            recovery.resume(self.base, replace(self.escrow, submit=stop), self.journals)
        self.assertTrue(self.host.exists())
        self.resume()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_host_lost_during_revocation(self):
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()
        self.owner.escrow = replace(self.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.lose()
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.resume().checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_stale_host_is_preserved(self):
        self.lose()
        self.resume()
        self.host.rename(self.base.parent / "new")
        (self.base.parent / "retired").rename(self.host)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.resume()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_confirmation_interruption_does_not_repeat_rebuild(self):
        self.lose()
        with patch.object(recovery.ManagedTrust, "after_commit", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.resume()
        self.resume()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_unavailable_archives_block_install(self):
        self.lose()
        for name in ("archive-a", "archive-b"):
            path = self.vault / name / self.owner.receipt
            path.rename(path.with_suffix(".lost"))
        with self.assertRaises(ValueError):
            self.resume()
        self.assertFalse(self.host.exists())
        self.assertEqual(list(map(len, self.journals())), [1, 1])

    def test_foreign_keepers_cannot_rebuild(self):
        self.lose()
        wrong = replace(self.escrow, keys=self.escrow.keys[::-1])
        with self.assertRaisesRegex(ValueError, "foreign keeper policy"):
            recovery.resume(self.base, wrong, self.journals)
        self.assertFalse(self.host.exists())
