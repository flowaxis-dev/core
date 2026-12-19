from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from offline.trust import endorse, verify_policy
from offline.witness import key_id


class TrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        keys = {}
        for name in ("owner", "build", "audit", "release"):
            key = Path(tmp.name) / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name,
                            "-f", str(key)], check=True)
            keys[name] = key.with_suffix(".pub").read_text()
        cls.key = Path(tmp.name) / "owner"
        cls.owner = keys.pop("owner")
        cls.policy = dict(identity="a"*64, evidence_pin="b"*64, policy_pin="c"*64, reviewers=keys)
        cls.raw = json.dumps(dict(cls.policy, revoked=[])).encode()
        cls.head, sig = endorse(cls.policy["identity"], 1, "", cls.raw, cls.key)
        cls.first = (cls.raw, sig)
        cls.control = dict(identity=cls.policy["identity"], owner=cls.owner,
                           original_pin=sha256(cls.raw).hexdigest())

    def extend(self, previous, number, revoked, **changes):
        raw = json.dumps(dict(self.policy, revoked=revoked, **changes)).encode()
        head, sig = endorse(self.policy["identity"], number, previous, raw, self.key)
        return head, (raw, sig)

    def test_append_revocation_and_refuse_old_tip(self):
        retired = key_id(self.policy["reviewers"]["build"])
        tip, second = self.extend(self.head, 2, [retired])
        policy = verify_policy([self.first, second], expected_head=tip, **self.control)
        self.assertIn(retired, policy["revoked"])
        self.assertRaises(ValueError, verify_policy, [self.first], expected_head=tip, **self.control)
        self.assertRaises(ValueError, verify_policy, [second, self.first], expected_head=tip, **self.control)
        newer, third = self.extend(tip, 3, [])
        self.assertRaises(ValueError, verify_policy, [self.first, second, third],
                          expected_head=newer, **self.control)

    def test_reject_rebinding_even_with_owner_signature(self):
        tip, second = self.extend(self.head, 2, ["d"*64], evidence_pin="f"*64)
        self.assertRaises(ValueError, verify_policy, [self.first, second], expected_head=tip, **self.control)

    def test_reject_substitution(self):
        for control in (dict(self.control, owner=self.policy["reviewers"]["audit"]),
                        dict(self.control, original_pin="0"*64)):
            self.assertRaises(ValueError, verify_policy, [self.first], expected_head=self.head, **control)
        self.assertRaises(ValueError, verify_policy, [(self.raw+b" ", self.first[1])],
                          expected_head=self.head, **self.control)
