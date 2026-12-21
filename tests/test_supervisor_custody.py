from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import shutil
import unittest
from unittest.mock import patch

import test_fenced_host as fixtures
from offline import fenced_host as recovery
from offline import supervisor_custody as custody


class SupervisorCustodyTests(unittest.TestCase):
    backend = recovery
    resume = fixtures.FencedHostTests.resume
    lose = fixtures.FencedHostTests.lose

    def setUp(self):
        fixtures.FencedHostTests.setUp(self)
        self.supervisor = self.base/"supervisor"
        self.state = self.supervisor/"state"
        self.external = custody.domain(self.base)

    def test_recover_supervisor_and_reject_previous_session(self):
        self.owner.revoke()
        self.lose(self.supervisor)
        restored = self.resume()
        self.assertEqual(self.owner.receipt, restored.receipt)
        with self.assertRaisesRegex(ValueError, "stale writer"):
            self.owner.checkpoint()
        with self.assertRaisesRegex(ValueError, "inactive"):
            restored.checkpoint()
        self.assertEqual(list(map(len, self.journals())), [2, 2])

    def test_recover_all_domains_during_partial_revocation(self):
        def stop(i, data):
            self.escrow.submit(i, data)
            raise TimeoutError()

        self.owner.escrow = replace(self.escrow, submit=stop)
        with self.assertRaises(TimeoutError):
            self.owner.revoke()
        self.lose(self.host, self.anchor, self.vault, self.supervisor)
        restored = self.resume()
        with self.assertRaisesRegex(ValueError, "inactive"):
            restored.checkpoint()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_isolated_deployment_even_with_copied_authority(self):
        other = self.base.parent/"other"
        shutil.copytree(self.base, other)
        with self.assertRaisesRegex(ValueError, "missing independent"):
            recovery.resume(other, self.escrow, self.journals)
        shutil.copytree(self.external, custody.domain(other))
        with self.assertRaisesRegex(ValueError, "isolated"):
            recovery.resume(other, self.escrow, self.journals)
        self.owner.revoke()

    def test_full_copy_at_original_path_is_not_authoritative(self):
        for path in (self.base, self.external):
            original = path.with_name(path.name+"-saved")
            path.rename(original)
            shutil.copytree(original, path)
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.resume()
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.owner.revoke()

    def test_same_bytes_in_replacement_file_are_rejected(self):
        saved = self.base.parent/"saved"
        self.state.rename(saved)
        shutil.copyfile(saved, self.state)
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.resume()
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.owner.revoke()
        self.assertEqual(saved.read_bytes(), self.state.read_bytes())

    def test_replayed_session_at_same_inode_is_rejected(self):
        saved = self.state.read_bytes()
        current = self.resume()
        self.state.write_bytes(saved)
        for operation in (self.resume, self.owner.revoke, current.revoke):
            with self.assertRaisesRegex(ValueError, "stale supervisor"):
                operation()
        self.assertEqual(self.state.read_bytes(), saved)

    def test_interrupted_install_then_restart(self):
        self.lose(self.state)
        with patch.object(custody.os, "link", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.resume()
        self.assertFalse(self.state.exists())
        self.assertEqual(self.resume().receipt, self.owner.receipt)

    def test_orphaned_journal_prevents_replacement(self):
        self.lose(self.state)
        (self.supervisor/"state-journal").touch()
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.resume()
        self.assertFalse(self.state.exists())

    def test_concurrent_recovery_has_one_current_writer(self):
        self.lose(self.supervisor)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.resume) for _ in range(2)]
            owners = [job.result() for job in jobs]
        successful = 0
        for owner in owners:
            try:
                owner.checkpoint()
                successful += 1
            except ValueError as exc:
                self.assertIn("stale writer", str(exc))
        self.assertEqual(successful, 1)
        self.assertEqual(list(map(len, self.journals())), [1, 1])
