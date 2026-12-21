from base64 import b64encode
from dataclasses import asdict
from hashlib import sha256
from io import StringIO
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from offline.channel import Channel
from offline.guard import CLOCK_DOMAIN, LEASE, Clock, Guard, bootstrap
from offline.retention import DOMAIN, Ticket, WEEK
from offline.witness import Witness
from tools.signed_evidence import sign_message


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.keys = Path(tmp.name)
        for name in ("issuer", "clock"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "test", "-N", "",
                            "-f", str(cls.keys / name)], check=True)
        cls.public = (cls.keys / "issuer.pub").read_text()
        cls.trust = (cls.keys / "clock.pub").read_text()
        cls.ticket = Ticket(42, 11, 1, "a"*40, "b"*40, "c"*40, "aws-python",
                            sha256(b"fixture").hexdigest(), 100, 100+WEEK)
        cls.signature = sign_message(cls.ticket.message(), cls.keys / "issuer", DOMAIN)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.monotonic = self.enterContext(patch("offline.guard.time.monotonic", return_value=10))
        self.wall = self.enterContext(patch("offline.guard.time.time", return_value=110))
        witness = Witness.provision(self.root / "witness", self.public, 90)
        checkpoint = self.root / "anchor"
        bootstrap(witness, checkpoint)
        self.clock = Clock(witness.identity)
        self.grant = sign_message(f"{self.clock.challenge}/110".encode(), self.keys / "clock", CLOCK_DOMAIN)
        self.clock.authorize(110, self.grant, self.trust)
        self.guard = Guard(witness.path, witness.identity, checkpoint, self.clock)
        self.request = dict(ticket=asdict(self.ticket), public=self.public,
                            signature=b64encode(self.signature).decode(), register=True, claim=None, local=None)

    def test_rollback_after_claim(self):
        self.guard.request(self.request)
        stale = self.root / "before"
        shutil.copyfile(self.guard.path, stale)
        claim = dict(self.request, register=False, claim=[12, 110])
        self.guard.request(claim)
        restored = Guard(stale, self.guard.identity, self.guard.checkpoint, self.clock)
        with self.assertRaisesRegex(ValueError, "stale witness"):
            restored.request(claim)

    def test_rollback_after_revocation(self):
        self.guard.request(self.request)
        stale = self.root / "before"
        shutil.copyfile(self.guard.path, stale)
        self.guard.revoke(self.public)
        restored = Guard(stale, self.guard.identity, self.guard.checkpoint, self.clock)
        with self.assertRaisesRegex(ValueError, "stale witness"):
            restored.request(dict(self.request, register=False))
        with self.assertRaisesRegex(ValueError, "revoked"):
            self.guard.request(dict(self.request, register=False))

    def test_missing_and_foreign_anchor(self):
        for checkpoint in (self.root / "missing", self.root / "foreign"):
            if checkpoint.name == "foreign":
                bootstrap(Witness.provision(self.root / "other", self.public, 90), checkpoint)
            guard = Guard(self.guard.path, self.guard.identity, checkpoint, self.clock)
            self.assertRaises(ValueError, guard.request, self.request)

    def test_clock_replay_drift_and_timeout(self):
        other = Clock(self.guard.identity)
        self.assertRaises(ValueError, other.now)
        self.assertRaises(ValueError, other.authorize, 110, self.grant, self.trust)
        self.assertRaises(ValueError, self.clock.authorize, 110, self.grant, self.trust)
        for wall in (104, 116):
            self.wall.return_value = wall
            self.assertRaises(ValueError, self.clock.now)
        self.monotonic.return_value += LEASE
        self.wall.return_value = 110+LEASE
        self.assertRaises(ValueError, self.guard.request, self.request)

    def test_floor_survives_new_session(self):
        self.guard.request(self.request)
        clock = Clock(self.guard.identity)
        grant = sign_message(f"{clock.challenge}/109".encode(), self.keys / "clock", CLOCK_DOMAIN)
        clock.authorize(109, grant, self.trust)
        guard = Guard(self.guard.path, self.guard.identity, self.guard.checkpoint, clock)
        with self.assertRaisesRegex(ValueError, "stale witness or clock"):
            guard.request(dict(self.request, register=False))

    def test_caller_cannot_supply_time_or_admin_operation(self):
        for extra in (dict(path="new"), dict(rotate=True), dict(signature="bad")):
            self.assertRaises(ValueError, self.guard.request, dict(self.request, **extra))
        self.guard.request(self.request)
        self.assertRaises(ValueError, self.guard.request, dict(self.request, register=False, claim=[12, 100]))
        self.guard.request(dict(self.request, register=False, claim=[12, 110]))

    def test_denied_or_broken_pipe(self):
        for reply in ("", "denied\n", "accepted extra\n"):
            channel = Channel(StringIO(reply), StringIO())
            with self.assertRaises(ValueError):
                with channel.observe(self.ticket, self.public, signature=self.signature):
                    self.fail("released without witness")

    def test_windows_armor_and_exact_message(self):
        windows = self.signature.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        signed = dict(self.request, signature=b64encode(windows).decode())
        changed = dict(signed, ticket=dict(signed["ticket"], attempt=2))
        self.assertRaises(ValueError, self.guard.request, changed)
        self.guard.request(signed)

    def test_expired_claim_even_with_fresh_clock_grant(self):
        self.guard.request(self.request)
        clock = Clock(self.guard.identity)
        epoch = self.ticket.issued + 86400
        self.wall.return_value = epoch
        grant = sign_message(f"{clock.challenge}/{epoch}".encode(), self.keys / "clock", CLOCK_DOMAIN)
        clock.authorize(epoch, grant, self.trust)
        guard = Guard(self.guard.path, self.guard.identity, self.guard.checkpoint, clock)
        with self.assertRaisesRegex(ValueError, "invalid claim"):
            guard.request(dict(self.request, register=False, claim=[12, epoch-1]))
        self.wall.return_value = 110
        with self.assertRaisesRegex(ValueError, "stale witness or clock"):
            self.guard.request(dict(self.request, register=False))
        self.wall.return_value = epoch
        guard.request(dict(self.request, register=False))
