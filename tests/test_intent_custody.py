from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import unittest

from offline import channel_registry, intent_custody as custody
from offline.channel_registry import Registry


class IntentCustodyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.identity = secrets.token_hex(32)
        self.pin = secrets.token_hex(48)
        self.key = secrets.token_bytes(32)
        self.private = list(self.paths("sign", 2))
        self.keys = self.generate(self.private)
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

    @staticmethod
    def generate(paths):
        for key in paths:
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        return tuple(key.with_suffix(".pub").read_text().strip() for key in paths)

    def with_reserves(self, authority=None):
        reserves = self.paths("reserve", 2)
        keys = self.generate(reserves)
        self.escrow = custody.Escrow(self.keys, self.submit, keys, authority)
        self.stores = list(self.paths("v2journal", 2))
        for store in self.stores:
            custody.provision(store, self.identity, self.escrow.enrollment)
        path, *mirrors = self.paths("v2")
        self.owner = Registry.provision(path, self.identity, self.key, self.pin,
                                        mirrors=mirrors, escrow=self.escrow)
        return reserves

    def seed(self, slot, key):
        fresh = self.root / ("restored" + str(slot))
        self.escrow.restore_keeper(fresh, slot, self.identity, self.owner.receipt, self.journals())
        self.stores[slot] = fresh
        self.private[slot] = key

    def test_both_standbys_in_order_preserve_revocation_and_rebuild(self):
        reserves = self.with_reserves()
        self.owner.revoke()
        for i in (1, 0):
            self.seed(i, reserves[i])
            self.owner.activate_keeper(i, self.journals())
            with self.assertRaises(ValueError):
                self.owner.activate_keeper(i, self.journals())
            with self.assertRaisesRegex(ValueError, "inactive"):
                self.owner.checkpoint()
        self.assertEqual(self.escrow.active(self.escrow.reconstruct(
            self.identity, self.owner.receipt, self.journals())), self.escrow.reserves)
        path, *mirrors = self.paths("rebuilt")
        new = Registry.rebuild_set(path, self.identity, self.owner.receipt, mirrors=mirrors,
                                   escrow=self.escrow, journals=self.journals())
        new.recover(secrets.token_bytes(32))
        self.assertEqual(new.checkpoint(), self.pin)

    def test_restore_only_from_current_pair_without_resigning(self):
        before = self.journals()
        self.owner.rotate(self.key, secrets.token_bytes(32))
        target = self.root / "replacement"
        for bad in (before, self.journals()[:1], self.journals()[::-1]):
            with self.assertRaises(ValueError):
                self.escrow.restore_keeper(target, 0, self.identity, self.owner.receipt, bad)
            self.assertFalse(target.exists())
        self.escrow.restore_keeper(target, 0, self.identity, self.owner.receipt, self.journals())
        self.assertEqual(custody.read(target), self.journals()[0])
        with self.assertRaises(FileExistsError):
            self.escrow.restore_keeper(target, 0, self.identity, self.owner.receipt, self.journals())
        with self.assertRaises(ValueError):
            self.owner.activate_keeper(0, self.journals())

    def test_no_self_nomination_or_reserve_reuse(self):
        with self.assertRaises(ValueError):
            custody.Escrow(self.keys, self.submit, self.keys).enrollment
        self.with_reserves()
        previous = self.owner.receipt
        with self.assertRaisesRegex(ValueError, "signature"):
            self.owner.activate_keeper(0, self.journals())
        self.assertEqual(self.owner.receipt, previous)

    def interrupt(self, operation, stop):
        retained = []
        self.owner.retain_intent = retained.append

        def submit(i, data):
            result = self.submit(i, data)
            if i == stop:
                raise TimeoutError()
            return result
        self.owner.escrow = custody.Escrow(self.keys, submit, self.escrow.reserves, self.escrow.authority)
        with self.assertRaises(TimeoutError):
            operation()
        self.owner = Registry(self.owner.path, self.identity, self.owner.receipt,
                              self.owner.mirrors, escrow=self.escrow)
        return retained[0]

    def test_restart_with_partial_activation(self):
        reserves = self.with_reserves()
        self.seed(0, reserves[0])
        intent = self.interrupt(lambda: self.owner.activate_keeper(0, self.journals()), 0)
        self.owner.reconcile_deposits(self.journals(), intent)
        self.owner.revoke()
        self.assertEqual(list(map(len, self.journals())), [3, 3])

    def test_reconcile_only_authenticated_exact_pending_operation(self):
        intent = self.interrupt(self.owner.revoke, 0)
        a, b = self.journals()
        corrupted = (a[1][0], b"invalid")
        for bad in ((a[:1], b), (a, []), (a+a, b), ([a[0], corrupted], b), (a, b+[a[1]])):
            with self.assertRaises(ValueError):
                self.owner.reconcile_deposits(bad, intent)
        with self.assertRaises(ValueError):
            self.owner.reconcile_deposits((a, b), "wrong")
        self.assertEqual(self.journals(), (a, b))
        self.owner.reconcile_deposits((a, b), intent)
        with self.assertRaises(ValueError):
            self.owner.reconcile_deposits((a, b), intent)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()

    def test_both_acknowledgements_lost(self):
        successor = secrets.token_bytes(32)
        intent = self.interrupt(lambda: self.owner.rotate(self.key, successor), 1)
        pending = self.journals()
        self.owner.reconcile_deposits(pending, intent)
        self.assertEqual(self.journals(), pending)
        self.owner.rotate(successor, secrets.token_bytes(32))

    def test_custodian_changes_require_original_exchange(self):
        rows = self.escrow.reconstruct(self.identity, self.previous, self.journals())
        row = (2, "prepare", rows[0][2], secrets.token_hex(48))
        self.escrow.retain(self.identity, rows + [row])
        intent = channel_registry._intent(self.identity, self.previous, row)
        with self.assertRaisesRegex(ValueError, "original external operation"):
            self.owner.reconcile_deposits(self.journals(), intent)
        self.assertEqual(self.owner.checkpoint(), self.pin)

    def test_lost_activation_receipt_uses_incoming_public_key(self):
        reserves = self.with_reserves()
        previous = self.owner.receipt
        self.seed(1, reserves[1])
        self.owner.activate_keeper(1, self.journals())
        proofs = tuple(j[-1] for j in self.journals())
        args = dict(mirrors=self.owner.mirrors, escrow=self.escrow)
        old_signature = custody.sign_message(proofs[1][0], self.root/"sign1"/"file", custody.DOMAIN)
        with self.assertRaisesRegex(ValueError, "signature"):
            Registry.recover_receipt(self.owner.path, self.identity, previous,
                                     proofs=(proofs[0], (proofs[1][0], old_signature)), **args)
        restored = Registry.recover_receipt(self.owner.path, self.identity, previous,
                                            proofs=proofs, **args)
        self.assertEqual(restored.receipt, self.owner.receipt)

    def emergency(self):
        self.authority, = self.paths("authority", 1)
        public, = self.generate([self.authority])
        self.standbys = self.with_reserves(public)
        self.next_keys = self.paths("next", 2)
        self.next_public = self.generate(self.next_keys)

    def approve(self, keys, private=None):
        data = custody.authorization(self.identity, self.owner.receipt, "recover-both", keys)
        return custody.sign_message(data, private or self.authority, custody.AUTH_DOMAIN)

    def accept(self, slot):
        data = custody.authorization(self.identity, self.owner.receipt,
                                     "renew-" + str(slot), (self.next_public[slot],))
        return custody.sign_message(data, self.next_keys[slot], custody.AUTH_DOMAIN)

    def stage_pair(self, keys, name):
        exports = self.journals()
        for i, path in enumerate(self.paths(name, 2)):
            self.escrow.restore_keeper(path, i, self.identity, self.owner.receipt, exports)
            self.stores[i], self.private[i] = path, keys[i]

    def test_two_recoveries_across_renewal_and_rebuild(self):
        self.emergency()
        self.stage_pair(self.standbys, "first")
        proof = self.approve(self.escrow.reserves)
        self.owner.recover_keepers(proof, self.journals())
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        for slot in (0, 1):
            self.owner.renew_reserve(slot, self.next_public[slot], self.accept(slot), self.journals())
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        self.owner.recover(secrets.token_bytes(32))
        self.stage_pair(self.next_keys, "second")
        with self.assertRaises(ValueError):
            self.owner.recover_keepers(proof, self.journals())
        self.owner.recover_keepers(self.approve(self.next_public), self.journals())
        path, *pair = self.paths("final")
        restored = Registry.rebuild_set(path, self.identity, self.owner.receipt, mirrors=pair,
                                        escrow=self.escrow, journals=self.journals())
        with self.assertRaisesRegex(ValueError, "inactive"):
            restored.checkpoint()
        restored.recover(secrets.token_bytes(32))
        self.assertEqual(restored.checkpoint(), self.pin)

    def test_reject_foreign_or_stale_emergency_approval_before_deposit(self):
        self.emergency()
        stale = self.approve(self.escrow.reserves)
        self.owner.revoke()
        before = self.journals()
        for bad in (stale, self.approve(self.escrow.reserves[::-1]),
                    self.approve(self.escrow.reserves, self.private[0]), b"invalid"):
            with self.assertRaises(ValueError):
                self.owner.recover_keepers(bad, before)
        self.assertEqual(self.journals(), before)

    def test_renew_only_spent_slot_with_fresh_bound_key(self):
        self.emergency()
        stale = self.accept(0)
        with self.assertRaises(ValueError):
            self.owner.renew_reserve(0, self.next_public[0], stale, self.journals())
        self.seed(0, self.standbys[0])
        self.owner.activate_keeper(0, self.journals())
        before = self.journals()
        for public in (*self.keys, *self.escrow.reserves, self.escrow.authority):
            with self.assertRaisesRegex(ValueError, "fresh reserve"):
                self.owner.renew_reserve(0, public, stale, before)
        with self.assertRaises(ValueError):
            self.owner.recover_keepers(self.approve(self.escrow.reserves), before)
        with self.assertRaises(ValueError):
            self.owner.renew_reserve(0, self.next_public[0], stale, before)
        self.assertEqual(self.journals(), before)
        self.owner.renew_reserve(0, self.next_public[0], self.accept(0), before)
        self.stage_pair((self.next_keys[0], self.private[1]), "single")
        self.owner.activate_keeper(0, self.journals())
        self.assertEqual(self.owner.checkpoint(), self.pin)

    def test_partial_dual_activation_and_renewal(self):
        self.emergency()
        self.stage_pair(self.standbys, "first")
        proof = self.approve(self.escrow.reserves)
        intent = self.interrupt(lambda: self.owner.recover_keepers(proof, self.journals()), 0)
        self.owner.reconcile_deposits(self.journals(), intent)
        acceptance = self.accept(1)
        intent = self.interrupt(lambda: self.owner.renew_reserve(
            1, self.next_public[1], acceptance, self.journals()), 0)
        self.owner.reconcile_deposits(self.journals(), intent)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()

    def test_no_implicit_emergency_authority(self):
        self.with_reserves()
        with self.assertRaises(ValueError):
            custody.Escrow(self.keys, self.submit, self.escrow.reserves, self.keys[0]).enrollment
        with self.assertRaises(ValueError):
            self.owner.recover_keepers(b"approval", self.journals())
        with self.assertRaises(ValueError):
            self.owner.renew_reserve(1, self.keys[1], b"accept", self.journals())

    def succession(self, action, i=0, previous=None, signer=None):
        data = custody.authorization(self.identity, self.owner.receipt, action,
                                     (previous or self.escrow.authority, self.next_public[i]))
        return tuple(custody.sign_message(data, key, custody.AUTH_DOMAIN)
                     for key in (signer or self.authority, self.next_keys[i]))

    def nominate(self):
        self.owner.nominate_authority(self.next_public[0], *self.succession("nominate-authority"),
                                      self.journals())

    def test_rotation_retires_old_authority_and_clears_nominee(self):
        self.emergency()
        self.nominate()
        self.owner.rotate_authority(self.next_public[1], *self.succession("rotate-authority", 1),
                                    self.journals())
        self.assertEqual(self.owner.checkpoint(), self.pin)
        with self.assertRaisesRegex(ValueError, "preauthorized"):
            self.owner.recover_authority(self.succession("recover-authority")[1], self.journals())
        self.stage_pair(self.standbys, "restore")
        with self.assertRaisesRegex(ValueError, "signature"):
            self.owner.recover_keepers(self.approve(self.escrow.reserves), self.journals())
        self.owner.recover_keepers(self.approve(self.escrow.reserves, self.next_keys[1]), self.journals())
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()

    def test_emergency_authority_requires_current_nominee_and_suspends(self):
        self.emergency()
        stale = self.succession("recover-authority")[1]
        with self.assertRaisesRegex(ValueError, "preauthorized"):
            self.owner.recover_authority(stale, self.journals())
        self.nominate()
        for invalid in (stale, self.succession("recover-authority", 1)[1],
                        self.succession("rotate-authority")[1]):
            with self.assertRaisesRegex(ValueError, "signature"):
                self.owner.recover_authority(invalid, self.journals())
        acceptance = self.succession("recover-authority")[1]
        intent = self.interrupt(lambda: self.owner.recover_authority(acceptance, self.journals()), 0)
        self.owner.reconcile_deposits(self.journals(), intent)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        with self.assertRaises(ValueError):
            self.owner.recover_authority(acceptance, self.journals())
        self.stage_pair(self.standbys, "after")
        self.owner.recover_keepers(self.approve(self.escrow.reserves, self.next_keys[0]), self.journals())

    def test_authority_change_requires_both_signatures_and_fresh_key(self):
        self.emergency()
        approval, acceptance = self.succession("rotate-authority")
        before = self.journals()
        for bad in ((approval, approval), (acceptance, acceptance), (acceptance, approval)):
            with self.assertRaisesRegex(ValueError, "signature"):
                self.owner.rotate_authority(self.next_public[0], *bad, before)
        for old in (*self.keys, *self.escrow.reserves, self.escrow.authority):
            with self.assertRaisesRegex(ValueError, "fresh authority"):
                self.owner.nominate_authority(old, approval, acceptance, before)
        self.assertEqual(before, self.journals())
        self.nominate()
        with self.assertRaisesRegex(ValueError, "fresh authority"):
            self.owner.rotate_authority(self.next_public[0], approval, acceptance, self.journals())

    def test_archived_exports_replace_both_lost_journals_after_rotation(self):
        self.emergency()
        self.owner.rotate_authority(self.next_public[0], *self.succession("rotate-authority"), self.journals())
        archive = self.root / "archive"
        receipt = self.owner.receipt
        original = self.journals()
        digest = self.escrow.archive_exports(archive, self.identity, receipt, original)
        self.stores = self.paths("replacement", 2)
        self.private = self.standbys
        pair = self.escrow.recover_exports(archive, self.identity, receipt, digest)
        self.assertEqual(pair, original)
        for i, target in enumerate(self.stores):
            self.escrow.restore_keeper(target, i, self.identity, receipt, pair)
        self.owner.recover_keepers(self.approve(self.escrow.reserves, self.next_keys[0]), self.journals())
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()

    def test_export_archive_rejects_rollback_corruption_and_partial_evidence(self):
        archive = self.root / "archive"
        args = (archive, self.identity, self.previous)
        with self.assertRaises(ValueError):
            self.escrow.archive_exports(*args, self.journals()[:1])
        self.assertFalse(archive.exists())
        digest = self.escrow.archive_exports(*args, self.journals())
        with self.assertRaises(FileExistsError):
            self.escrow.archive_exports(*args, self.journals())
        self.owner.revoke()
        with self.assertRaises(ValueError):
            self.escrow.recover_exports(archive, self.identity, self.owner.receipt, digest)
        with self.assertRaises(ValueError):
            self.escrow.recover_exports(archive, secrets.token_hex(32), self.previous, digest)
        archive.write_bytes(archive.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "unexpected export"):
            self.escrow.recover_exports(*args, digest)

    def joint_proof(self, action="recover-joint", reverse=False):
        pair = self.escrow.reserves
        targets = (self.escrow.authority, self.next_public[0], *(pair[::-1] if reverse else pair))
        data = custody.authorization(self.identity, self.owner.receipt, action, targets)
        return tuple(custody.sign_message(data, key, custody.AUTH_DOMAIN)
                     for key in (self.authority, self.next_keys[0]))

    def authorize_joint(self):
        self.nominate()
        self.owner.authorize_joint(*self.joint_proof("authorize-joint"), self.journals())

    def test_joint_recovery_consumes_all_roles_and_survives_restart(self):
        self.emergency()
        self.authorize_joint()
        self.stage_pair(self.standbys, "joint")
        proof = self.joint_proof()[1]
        previous = self.owner.receipt
        intent = self.interrupt(lambda: self.owner.recover_joint(proof, self.journals()), 0)
        self.assertEqual(self.owner.receipt, previous)
        self.owner.reconcile_deposits(self.journals(), intent)
        rows = self.escrow.reconstruct(self.identity, self.owner.receipt, self.journals())
        self.assertEqual(self.escrow.active(rows), self.escrow.reserves)
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.owner.checkpoint()
        with self.assertRaises(ValueError):
            self.owner.recover_joint(proof, self.journals())
        with self.assertRaises(ValueError):
            self.owner.recover_authority(proof, self.journals())
        with self.assertRaises(ValueError):
            self.owner.activate_keeper(1, self.journals())
        self.owner.recover(secrets.token_bytes(32))
        self.assertEqual(self.owner.checkpoint(), self.pin)

    def test_joint_loss_requires_explicit_prior_authorization(self):
        self.emergency()
        with self.assertRaises(ValueError):
            self.owner.authorize_joint(*self.joint_proof("authorize-joint"), self.journals())
        self.nominate()
        before = self.journals()
        with self.assertRaisesRegex(ValueError, "joint authorization"):
            self.owner.recover_joint(self.joint_proof()[1], before)
        approval, acceptance = self.joint_proof("authorize-joint")
        for proofs in ((approval, approval), (acceptance, acceptance),
                       self.joint_proof("authorize-joint", reverse=True)):
            with self.assertRaisesRegex(ValueError, "signature"):
                self.owner.authorize_joint(*proofs, before)
        self.assertEqual(self.journals(), before)

    def test_joint_loss_rejects_stale_reordered_and_wrong_signer(self):
        self.emergency()
        self.authorize_joint()
        stale = self.joint_proof()[1]
        self.owner.revoke()
        before = self.journals()
        for bad in (stale, self.joint_proof(reverse=True)[1], self.joint_proof()[0],
                    self.joint_proof("authorize-joint")[1]):
            with self.assertRaisesRegex(ValueError, "signature"):
                self.owner.recover_joint(bad, before)
        self.assertEqual(self.journals(), before)

    def test_new_nominee_invalidates_joint_authorization(self):
        self.emergency()
        self.authorize_joint()
        self.owner.nominate_authority(self.next_public[1], *self.succession("nominate-authority", 1),
                                      self.journals())
        with self.assertRaisesRegex(ValueError, "joint authorization"):
            self.owner.recover_joint(self.joint_proof()[1], self.journals())

    def test_replica_selection_replacement_and_total_loss(self):
        paths = self.paths("archives", 4)
        args = (self.identity, self.owner.receipt)
        digest = self.escrow.archive_exports(paths[0], *args, self.journals())
        pins = (*args, digest)
        self.escrow.replicate_exports(paths[0], paths[1], *pins)
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        paths[0].write_bytes(b"damaged")
        pair, bad = self.escrow.recover_replicas(paths[:3], *pins)
        self.assertEqual(pair, self.journals())
        self.assertEqual(bad, (0, 2))
        with self.assertRaises(FileExistsError):
            self.escrow.replicate_exports(paths[1], paths[0], *pins)
        self.escrow.replicate_exports(paths[1], paths[3], *pins)
        self.assertEqual(self.escrow.recover_replicas((paths[1], paths[3]), *pins)[1], ())
        with self.assertRaises(ValueError):
            self.escrow.recover_replicas((paths[0], paths[2]), *pins)
        self.assertEqual(paths[0].read_bytes(), b"damaged")

    def test_replicas_reject_shared_directory_wrong_pin_and_stale_majority(self):
        a, b, current = self.paths("archives")
        digest = self.escrow.archive_exports(a, self.identity, self.previous, self.journals())
        self.escrow.replicate_exports(a, b, self.identity, self.previous, digest)
        self.owner.revoke()
        args = (self.identity, self.owner.receipt)
        with self.assertRaises(ValueError):
            self.escrow.recover_replicas((a, b), *args, digest)
        with self.assertRaises(ValueError):
            self.escrow.replicate_exports(a, current, *args, digest)
        self.assertFalse(current.exists())
        pin = self.escrow.archive_exports(current, *args, self.journals())
        self.assertEqual(self.escrow.recover_replicas((a, b, current), *args, pin)[1], (0, 1))
        for paths in ((current,), (current, current), (current, current.parent/"copy")):
            with self.assertRaises(ValueError):
                self.escrow.recover_replicas(paths, *args, pin)
        with self.assertRaises(ValueError):
            self.escrow.recover_replicas((a, current), *args, "wrong")
