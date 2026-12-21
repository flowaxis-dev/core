from concurrent.futures import ThreadPoolExecutor
from hashlib import sha384
from io import StringIO
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
from contextlib import closing
import socket
import tempfile
import unittest
from unittest.mock import patch

from offline import custody_channel as channel, transfer
from offline.channel_registry import Registry


class CustodianTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "source"
        self.other = self.path.with_name("replacement")
        self.identity = transfer.provision(self.path)
        self.key = secrets.token_bytes(32)
        self.start = transfer.snapshot(self.path, self.identity)
        self.pin = sha384(self.start).hexdigest()
        self.request = ("prepare", self.identity, 1, None, "a"*96, "b"*64)

    def register(self):
        directory = self.path.parent / "operator"
        directory.mkdir()
        return Registry.provision(directory / "history", self.identity, self.key, self.pin)

    def send(self, *request, registry=None):
        def server(sock):
            with sock, sock.makefile("r") as reader, sock.makefile("w") as writer:
                if registry:
                    registry.serve(reader, writer, self.key, self.path)
                else:
                    channel.serve(reader, writer, self.key, self.path, self.identity)

        with ThreadPoolExecutor(1) as pool:
            client, peer = socket.socketpair()
            client.settimeout(5)
            peer.settimeout(5)
            worker = pool.submit(server, peer)
            with client, client.makefile("r") as reader, client.makefile("w") as writer:
                if registry:
                    reply = registry.call(reader, writer, self.key, *request)
                else:
                    reply, self.pin = channel.call(reader, writer, self.key, self.pin, *request)
            worker.result()
            return reply

    def test_restore_pending_then_continue_over_authenticated_pipe(self):
        self.assertEqual(self.send(*self.request), self.request)
        pending = transfer.snapshot(self.path, self.identity)
        self.assertEqual(self.pin, sha384(pending).hexdigest())
        transfer.restore(self.other, self.identity, pending, expected=self.pin)
        self.path = self.other
        self.assertEqual(self.send("nonce", self.identity, 1, None, None), "b"*64)
        self.send("reserved", *self.request[1:5])
        self.send("confirm", *self.request[1:5])
        self.send("check", *self.request[1:5])
        self.assertNotEqual(self.pin, sha384(pending).hexdigest())
        self.assertRaises(ValueError, transfer.restore, self.other.with_suffix(".old"),
                          self.identity, pending, expected=self.pin)

    def test_changed_foreign_old_or_occupied_backup(self):
        self.send(*self.request)
        data = transfer.snapshot(self.path, self.identity)
        for bad in (data+b" ", self.start, data.replace(b"b"*64, b"c"*64)):
            self.assertRaises(ValueError, transfer.restore, self.other, self.identity, bad, expected=self.pin)
        self.assertRaises(ValueError, transfer.restore, self.other, "0"*64, data, expected=self.pin)
        self.assertFalse(self.other.exists())
        self.assertRaises(FileExistsError, transfer.restore, self.path, self.identity, data, expected=self.pin)
        self.assertEqual(data, transfer.snapshot(self.path, self.identity))

    def test_live_rollback_blocks_writes_even_with_matching_identity(self):
        transfer.restore(self.other, self.identity, self.start, expected=self.pin)
        self.send(*self.request)
        with self.assertRaisesRegex(ValueError, "stale"):
            transfer.exchange(self.other, *self.request, expected=self.pin)
        self.assertEqual(transfer.snapshot(self.other, self.identity), self.start)

    def test_tampered_or_replayed_request_cannot_write(self):
        client, server = "c"*64, "d"*64
        context = (self.identity, client, server)
        tag = channel._tag(self.key, "request", context, self.pin, self.request)
        for salt, key, request in ((server, self.key, (*self.request[:-1], "f"*64)),
                                   ("e"*64, self.key, self.request),
                                   (server, secrets.token_bytes(32), self.request)):
            frame = json.dumps([client])+"\n"+json.dumps([self.pin, request, tag])+"\n"
            with patch.object(channel.secrets, "token_hex", return_value=salt):
                self.assertRaises(ValueError, channel.serve, StringIO(frame), StringIO(), key,
                                  self.path, self.identity)
        self.assertEqual(transfer.snapshot(self.path, self.identity), self.start)

    def test_wrong_peer_stale_hello_and_bad_reply(self):
        server = "a"*64
        context = (self.identity, "b"*64, server)
        hello = json.dumps([server, channel._tag(self.key, "hello", context)])+"\n"
        for salt, key in (("c"*64, self.key), ("b"*64, secrets.token_bytes(32))):
            out = StringIO()
            with patch.object(channel.secrets, "token_hex", return_value=salt):
                self.assertRaises(ValueError, channel.call, StringIO(hello), out, key, self.pin, *self.request)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
        tag = channel._tag(self.key, "request", context, self.pin, self.request)
        mac = channel._tag(self.key, "reply", context, tag, self.request, self.pin)
        with patch.object(channel.secrets, "token_hex", return_value=context[1]):
            for response in ("", "x"*4096, json.dumps([self.request, "0"*96, mac])+"\n"):
                self.assertRaises(ValueError, channel.call, StringIO(hello+response), StringIO(),
                                  self.key, self.pin, *self.request)

    def test_lost_authenticated_replies_retry_only_the_exact_last_append(self):
        before = self.pin
        self.send(*self.request)
        pending = self.pin
        self.pin = before
        self.send(*self.request)
        self.assertEqual(self.pin, pending)
        self.assertRaises(ValueError, transfer.exchange, self.path, *self.request[:-1],
                          "e"*64, expected=before)
        confirm = ("confirm", *self.request[1:5])
        self.assertRaises(ValueError, transfer.exchange, self.path, *confirm, expected=before)
        self.send(*confirm)
        confirmed = self.pin
        self.pin = pending
        self.send(*confirm)
        self.assertEqual(confirmed, self.pin)
        self.assertRaises(ValueError, transfer.exchange, self.path, *confirm, expected=before)
        self.assertRaises(ValueError, transfer.exchange, self.path, *self.request, expected=pending)

    def test_invalid_log_rejected_even_with_matching_file_digest(self):
        for events, nonces in (([[2, "a"*96]], []),
                               ([[1, "a"*96], [2, "b"*96]], []),
                               ([], [[1, "b"*64]])):
            data = json.dumps(["flowaxis-custodian-v1", self.identity, events, nonces],
                              separators=(",", ":")).encode()
            self.assertRaises(ValueError, transfer.restore, self.other, self.identity, data,
                              expected=sha384(data).hexdigest())
            self.assertFalse(self.other.exists())

    def test_rotation_preserves_pending_recovery_and_blocks_retired_key(self):
        registry = self.register()
        self.send(*self.request, registry=registry)
        data = transfer.snapshot(self.path, self.identity)
        pending = registry.checkpoint()
        self.assertEqual(pending, sha384(data).hexdigest())
        old, successor = self.key, secrets.token_bytes(32)
        registry.rotate(old, successor)
        self.assertEqual(registry.checkpoint(), pending)
        self.assertRaises(ValueError, registry.serve, None, None, old, self.path)
        self.assertRaises(ValueError, registry.call, None, None, old, *self.request)
        self.assertRaises(ValueError, registry.rotate, successor, old)
        self.key = successor
        registry = Registry(registry.path, self.identity, registry.receipt)
        transfer.restore(self.other, self.identity, data, expected=registry.checkpoint())
        self.path = self.other
        before = registry.receipt
        self.assertEqual(self.send("nonce", self.identity, 1, None, None, registry=registry), "b"*64)
        self.assertEqual(registry.receipt, before)
        self.send("confirm", *self.request[1:5], registry=registry)
        self.assertNotEqual(registry.checkpoint(), pending)
        self.assertRaises(ValueError, transfer.restore, self.path.with_suffix(".old"), self.identity,
                          data, expected=registry.checkpoint())
        for key in (old, successor):
            self.assertNotIn(key, registry.path.read_bytes())

    def test_revocation_and_independent_recovery(self):
        registry = self.register()
        new = secrets.token_bytes(32)
        self.assertRaises(ValueError, registry.recover, new)
        self.assertRaises(ValueError, registry.rotate, new, new)
        self.assertRaises(ValueError, registry.rotate, None, new)
        registry.revoke()
        self.assertRaises(ValueError, registry.checkpoint)
        self.assertRaises(ValueError, registry.revoke)
        self.assertRaises(ValueError, registry.call, None, None, self.key, *self.request)
        self.assertRaises(ValueError, registry.rotate, self.key, new)
        self.assertRaises(ValueError, registry.recover, self.key)
        registry.recover(new)
        self.assertRaises(ValueError, registry.serve, None, None, self.key, self.path)
        self.key = new
        self.send(*self.request, registry=registry)
        self.assertEqual(registry.checkpoint(), sha384(transfer.snapshot(self.path, self.identity)).hexdigest())

    def test_registry_rollback_foreign_scope_and_missing_file(self):
        registry = self.register()
        before = registry.receipt
        stale = registry.path.with_suffix(".old")
        stale.write_bytes(registry.path.read_bytes())
        registry.rotate(self.key, secrets.token_bytes(32))
        for invalid in (Registry(stale, self.identity, registry.receipt),
                        Registry(registry.path, self.identity, before),
                        Registry(registry.path, "0"*64, registry.receipt),
                        Registry(self.other, self.identity, registry.receipt)):
            self.assertRaises(ValueError, invalid.checkpoint)
            self.assertRaises(ValueError, invalid.revoke)
        self.assertFalse(self.other.exists())

    def test_managed_pipe_denies_unbound_hello(self):
        registry = self.register()
        context = (self.identity, "b"*64, "c"*64)
        hello = json.dumps([context[2], channel._tag(self.key, "hello", context)])+"\n"
        before = registry.receipt
        with patch.object(channel.secrets, "token_hex", return_value=context[1]):
            self.assertRaises(ValueError, registry.call, StringIO(hello), StringIO(), self.key, *self.request)
        self.assertEqual(before, registry.receipt)
        self.assertEqual(self.pin, registry.checkpoint())

    def test_lost_acknowledgement_can_be_retried_after_rotation(self):
        registry = self.register()
        receipt = registry.receipt
        original = channel.call

        def lost(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError

        with patch.object(channel, "call", side_effect=lost):
            self.assertRaises(TimeoutError, self.send, *self.request, registry=registry)
        self.assertEqual(receipt, registry.receipt)
        data = transfer.snapshot(self.path, self.identity)
        self.assertNotEqual(data, self.start)
        successor = secrets.token_bytes(32)
        registry.rotate(self.key, successor)
        self.key = successor
        self.send(*self.request, registry=registry)
        self.assertEqual(transfer.snapshot(self.path, self.identity), data)
        self.assertEqual(registry.checkpoint(), sha384(data).hexdigest())

    def test_only_one_rotation_from_the_same_receipt(self):
        registry = self.register()

        def rotate(_):
            owner = Registry(registry.path, self.identity, registry.receipt)
            try:
                owner.rotate(self.key, secrets.token_bytes(32))
                return owner
            except ValueError as error:
                self.assertIn("stale", str(error))

        with ThreadPoolExecutor(2) as pool:
            owners = list(pool.map(rotate, range(2)))
        self.assertEqual(owners.count(None), 1)
        self.assertEqual(next(owner for owner in owners if owner).checkpoint(), self.pin)
        self.assertRaises(ValueError, registry.checkpoint)

    def mirrored(self):
        paths = tuple(self.path.parent / name / "db" for name in ("operator", "east", "west"))
        for path in paths:
            path.parent.mkdir()
        return Registry.provision(paths[0], self.identity, self.key, self.pin, mirrors=paths[1:])

    def test_lost_receipt_after_rotation_then_revocation(self):
        owner = self.mirrored()
        self.send(*self.request, registry=owner)
        previous = owner.receipt
        successor = secrets.token_bytes(32)
        owner.rotate(self.key, successor)
        restored = Registry.recover_receipt(owner.path, self.identity, previous, mirrors=owner.mirrors)
        self.assertEqual(restored.receipt, owner.receipt)
        self.assertRaises(ValueError, restored.serve, None, None, self.key, self.path)
        self.key = successor
        restored.revoke()
        revoked = Registry.recover_receipt(owner.path, self.identity, owner.receipt, mirrors=owner.mirrors)
        self.assertRaises(ValueError, revoked.checkpoint)
        self.assertRaises(ValueError, Registry.recover_receipt, owner.path, self.identity, previous,
                          mirrors=owner.mirrors)
        self.key = secrets.token_bytes(32)
        revoked.recover(self.key)
        self.send("confirm", *self.request[1:5], registry=revoked)
        self.assertEqual(revoked.checkpoint(), sha384(transfer.snapshot(self.path, self.identity)).hexdigest())

    def test_coordinated_rollback_of_custodian_operator_receipt_and_one_mirror(self):
        owner = self.mirrored()
        self.send(*self.request, registry=owner)
        old = owner.receipt
        paths = (self.path, owner.path, *owner.mirrors)
        copies = tuple(p.with_suffix(".old") for p in paths)
        for original, copy in zip(paths, copies):
            shutil.copyfile(original, copy)
        self.send("confirm", *self.request[1:5], registry=owner)
        self.path = copies[0]
        for mirrors in (owner.mirrors, (copies[2], owner.mirrors[1]), (owner.mirrors[0], copies[3])):
            stale = Registry(copies[1], self.identity, old, mirrors)
            with self.assertRaisesRegex(ValueError, "diverge"):
                stale.serve(None, None, self.key, self.path)
            self.assertRaises(ValueError, stale.revoke)
            self.assertRaises(ValueError, Registry.recover_receipt, stale.path, self.identity, old,
                              mirrors=mirrors)
        stale = Registry(copies[1], self.identity, owner.receipt, copies[2:])
        self.assertRaises(ValueError, stale.checkpoint)

    def test_missing_swapped_or_omitted_registry_mirrors(self):
        owner = self.mirrored()
        for mirrors in ((), owner.mirrors[:1], owner.mirrors[::-1], (owner.mirrors[0],)*2,
                        (self.other, owner.mirrors[1])):
            self.assertRaises(ValueError, Registry(owner.path, self.identity, owner.receipt, mirrors).checkpoint)
            self.assertRaises(ValueError, Registry.recover_receipt, owner.path, self.identity, owner.receipt,
                              mirrors=mirrors)
        self.assertFalse(self.other.exists())

    def test_restore_operator_preserves_pending_and_refuses_stale_receipt(self):
        owner = self.mirrored()
        initial = owner.receipt
        self.send(*self.request, registry=owner)
        fresh = owner.path.with_suffix(".replacement")
        self.assertRaises(ValueError, Registry.restore, fresh, self.identity, initial, mirrors=owner.mirrors)
        self.assertFalse(fresh.exists())
        self.assertRaises(FileExistsError, Registry.restore, owner.path, self.identity, owner.receipt,
                          mirrors=owner.mirrors)
        restored = Registry.restore(fresh, self.identity, owner.receipt, mirrors=owner.mirrors)
        self.assertEqual(self.send("nonce", self.identity, 1, None, None, registry=restored), "b"*64)
        self.send("confirm", *self.request[1:5], registry=restored)
        self.assertRaises(ValueError, owner.checkpoint)

    def test_last_mirror_failure_rolls_back_all_registry_writes(self):
        owner = self.mirrored()
        before = owner.receipt
        with closing(sqlite3.connect(owner.mirrors[-1])) as db, db:
            db.execute("CREATE TRIGGER stop BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'fault'); END")
        self.assertRaises(sqlite3.IntegrityError, owner.revoke)
        self.assertEqual(owner.receipt, before)
        self.assertEqual(owner.checkpoint(), self.pin)
        self.assertRaises(ValueError, Registry.recover_receipt, owner.path, self.identity, before,
                          mirrors=owner.mirrors)

    def test_matching_but_invalid_successor_cannot_reactivate_revoked_key(self):
        owner = self.mirrored()
        owner.revoke()
        for path in (owner.path, *owner.mirrors):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO history SELECT 3,'recover',fingerprint,checkpoint FROM history WHERE seq=2")
        with self.assertRaisesRegex(ValueError, "invalid operator transition"):
            Registry.recover_receipt(owner.path, self.identity, owner.receipt, mirrors=owner.mirrors)

    def test_replace_both_roles_in_sequence_preserves_pending_enrollment(self):
        owner = self.mirrored()
        self.send(*self.request, registry=owner)
        pending = owner.checkpoint()
        for index, slot in enumerate(("east", "west")):
            old = owner
            original = old.mirrors[index]
            before = original.read_bytes()
            owner = old.replace_mirror(slot, original.with_suffix(".fresh"))
            self.assertEqual(owner.checkpoint(), pending)
            self.assertNotEqual(owner.receipt, old.receipt)
            self.assertEqual(before, original.read_bytes())
            self.assertRaises(ValueError, old.checkpoint)
            self.assertEqual(self.send("nonce", self.identity, 1, None, None, registry=owner), "b"*64)
        self.send("confirm", *self.request[1:5], registry=owner)

    def test_missing_and_corrupt_mirrors_stay_fenced_through_revocation(self):
        owner = self.mirrored()
        owner.revoke()
        east, west = owner.mirrors
        missing = east.with_suffix(".lost")
        owner.mirrors = (missing, west)
        owner = owner.replace_mirror("east", east.with_suffix(".fresh"))
        self.assertFalse(missing.exists())
        corrupt = west.with_suffix(".broken")
        corrupt.write_bytes(b"unavailable")
        owner.mirrors = (owner.mirrors[0], corrupt)
        owner = owner.replace_mirror("west", west.with_suffix(".fresh"))
        self.assertEqual(corrupt.read_bytes(), b"unavailable")
        self.assertRaises(ValueError, owner.checkpoint)
        self.assertRaises(ValueError, owner.rotate, self.key, secrets.token_bytes(32))
        self.assertRaises(ValueError, owner.recover, self.key)
        self.key = secrets.token_bytes(32)
        owner.recover(self.key)
        self.send(*self.request, registry=owner)

    def test_replacement_refuses_stale_or_missing_survivors_and_occupied_target(self):
        owner = self.mirrored()
        east, west = owner.mirrors
        target = east.with_suffix(".fresh")
        prior = owner.receipt
        old = west.with_suffix(".old")
        shutil.copyfile(west, old)
        owner.rotate(self.key, secrets.token_bytes(32))
        self.assertRaises(ValueError, owner.replace_mirror, "operator", target)
        self.assertRaises(ValueError, owner.replace_mirror, "east", east)
        self.assertRaises(ValueError, owner.replace_mirror, "east", west.with_suffix(".new"))
        self.assertRaises(ValueError, Registry(owner.path, self.identity, prior, owner.mirrors).replace_mirror,
                          "east", target)
        for wrong in (old, west.with_suffix(".missing"), east):
            bad = Registry(owner.path, self.identity, owner.receipt, (east, wrong))
            self.assertRaises(ValueError, bad.replace_mirror, "east", target)
        self.assertFalse(target.exists())
        target.write_bytes(b"occupied")
        self.assertRaises(FileExistsError, owner.replace_mirror, "east", target)
        self.assertEqual(target.read_bytes(), b"occupied")

    def test_joint_loss_restores_rotation_without_opening_primary(self):
        owner = self.mirrored()
        self.send(*self.request, registry=owner)
        previous = owner.receipt
        intents = []
        owner.retain_intent = intents.append
        successor = secrets.token_bytes(32)
        owner.rotate(self.key, successor)
        fresh = owner.path.with_suffix(".recovered")
        restored = Registry.restore_after_loss(fresh, self.identity, previous, mirrors=owner.mirrors,
                                               intent=intents[0])
        self.assertEqual(restored.receipt, owner.receipt)
        self.assertRaises(ValueError, restored.serve, None, None, self.key, self.path)
        self.key = successor
        self.send("confirm", *self.request[1:5], registry=restored)
        self.assertRaises(ValueError, owner.checkpoint)

    def test_joint_loss_requires_exact_evidence_and_both_roles(self):
        owner = self.mirrored()
        initial = owner.receipt
        intents = []
        owner.retain_intent = intents.append
        owner.revoke()
        previous = owner.receipt
        owner.recover(secrets.token_bytes(32))
        target = owner.path.with_suffix(".new")
        for prior, intent, pair in ((initial, intents[1], owner.mirrors),
                                    (previous, intents[0], owner.mirrors),
                                    (previous, None, owner.mirrors),
                                    (previous, intents[1], owner.mirrors[::-1]),
                                    (previous, intents[1], owner.mirrors[:1])):
            self.assertRaises(ValueError, Registry.restore_after_loss, target, self.identity, prior,
                              mirrors=pair, intent=intent)
            self.assertFalse(target.exists())

    def test_failed_intent_retention_and_uncommitted_intent_cannot_authorize_rebuild(self):
        owner = self.mirrored()
        before = owner.receipt
        intents = []

        def interrupted(value):
            intents.append(value)
            raise OSError("interrupted before commit")

        owner.retain_intent = interrupted
        self.assertRaises(OSError, owner.revoke)
        self.assertEqual(owner.receipt, before)
        self.assertEqual(owner.checkpoint(), self.pin)
        self.assertRaises(ValueError, Registry.restore_after_loss, owner.path.with_suffix(".new"), self.identity,
                          before, mirrors=owner.mirrors, intent=intents[0])
        owner.retain_intent = intents.append
        owner.rotate(self.key, secrets.token_bytes(32))
        self.assertRaises(ValueError, Registry.restore_after_loss, owner.path.with_suffix(".new"), self.identity,
                          before, mirrors=owner.mirrors, intent=intents[0])

    def test_competing_change_during_mirror_staging_stops_activation(self):
        from offline import channel_registry
        owner = self.mirrored()
        writer = Registry(owner.path, self.identity, owner.receipt, owner.mirrors)
        original = Registry._history

        def race(candidate, write=False, **kwargs):
            if write and candidate.mirrors != owner.mirrors:
                writer.revoke()
            return original(candidate, write, **kwargs)

        with patch.object(channel_registry.Registry, "_history", race):
            self.assertRaises(ValueError, owner.replace_mirror, "east", owner.mirrors[0].with_suffix(".new"))
        self.assertRaisesRegex(ValueError, "inactive", writer.checkpoint)

    def test_joint_loss_cannot_silently_undo_revocation(self):
        owner = self.mirrored()
        previous = owner.receipt
        intents = []
        owner.retain_intent = intents.append
        owner.revoke()
        fresh = owner.path.with_suffix(".fresh")
        restored = Registry.restore_after_loss(fresh, self.identity, previous, mirrors=owner.mirrors,
                                               intent=intents[0])
        self.assertEqual(restored.receipt, owner.receipt)
        self.assertRaises(ValueError, restored.checkpoint)
        self.assertRaises(ValueError, restored.recover, self.key)

    def test_interrupted_replacement_never_exposes_a_usable_history(self):
        owner = self.mirrored()
        target = owner.mirrors[0].with_suffix(".staged")
        before = owner.receipt
        def fail(_):
            raise OSError("activation interrupted")

        owner.retain_intent = fail
        self.assertRaises(OSError, owner.replace_mirror, "east", target)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone(), (0,))
        staged = Registry(owner.path, self.identity, before, (target, owner.mirrors[1]))
        self.assertRaises(ValueError, staged.checkpoint)
        self.assertEqual(owner.checkpoint(), self.pin)
