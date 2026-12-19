from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest

from offline import references as refs
from offline.witness import key_id
from tools.signed_evidence import sign_message


class OperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        keys = {}
        for name in ("original", "next", "left", "right", "witness"):
            key = cls.path / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)],
                           check=True)
            keys[name] = key.with_suffix(".pub").read_text()
        cls.original, cls.successor = keys["original"], keys["next"]
        cls.guardians = (keys["left"], keys["right"])
        cls.scope = ("a"*64, "b"*64)
        cls.records = [(b"first", b""), (b"second", b"")]
        first = refs.checkpoint(*cls.scope, 1, "", cls.original, cls.guardians, b"first")
        cls.initial = (None, sign_message(first, cls.path/"witness", refs.CUSTODY))
        prior = refs.receipt(first)
        mandate = refs.handover(*cls.scope, 2, prior, cls.original, cls.successor, "lost", cls.guardians)
        signatures = tuple(sign_message(mandate, cls.path/k, refs.HANDOVER) for k in ("left", "right"))
        acceptance = sign_message(mandate, cls.path/"next", refs.HANDOVER)
        cls.event = refs.Recovery(cls.successor, "lost", signatures, acceptance)
        second = refs.checkpoint(*cls.scope, 2, prior, cls.successor, cls.guardians, b"second", mandate)
        cls.proof = sign_message(second, cls.path/"witness", refs.CUSTODY)
        cls.custody = refs.Custody(keys["witness"], cls.guardians, (cls.initial, (cls.event, cls.proof)))
        cls.tip = refs.receipt(second)

    def verify(self, *, excluded=frozenset(), records=None, **changes):
        return refs._operators(*self.scope, self.original, self.records if records is None else records,
                               replace(self.custody, **changes), excluded, self.tip)

    def test_requires_two_guardians_and_successor(self):
        self.assertEqual(self.verify(), [self.original, self.successor])
        event = self.event
        a, b = event.approvals
        for bad in (replace(event, approvals=(a,)), replace(event, approvals=(a, a)),
                    replace(event, acceptance=b), replace(event, reason="planned"),
                    replace(event, reason="compromised"), replace(event, successor=self.original)):
            self.assertRaises(ValueError, self.verify, checkpoints=(self.initial, (bad, self.proof)))

    def test_roles_and_denials(self):
        for key in (*self.guardians, self.original, self.successor, self.custody.witness):
            self.assertRaises(ValueError, self.verify, excluded={key_id(key)})
        self.assertRaises(ValueError, self.verify, guardians=self.guardians[:1]*2)
        self.assertRaises(ValueError, self.verify, witness=self.guardians[0])

    def test_rollback_replay_and_witness_substitution(self):
        first, second = self.custody.checkpoints
        self.assertRaises(ValueError, self.verify, records=self.records[:1], checkpoints=(first,))
        self.assertRaises(ValueError, self.verify, checkpoints=(first,))
        self.assertRaises(ValueError, self.verify, checkpoints=(second, first))
        self.assertRaises(ValueError, self.verify, checkpoints=(first, (self.event, first[1])))
        self.assertRaises(ValueError, self.verify, records=self.records[::-1])
        self.assertRaises(ValueError, self.verify, records=self.records*2, checkpoints=(first, second)*2)
