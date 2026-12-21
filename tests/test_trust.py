from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from offline.trust import RECOVERY, Recovery, recovery_statement
from offline.trust import TRANSFER, Transfer, endorse, transfer_statement, verify_policy
from tools.signed_evidence import sign_message
from offline.witness import key_id


class TrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        keys = {}
        for name in ("owner", "new", "first", "second", "build", "audit", "release"):
            key = Path(tmp.name) / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name,
                            "-f", str(key)], check=True)
            keys[name] = key.with_suffix(".pub").read_text()
        cls.guardians = (keys.pop("first"), keys.pop("second"))
        cls.key = Path(tmp.name) / "owner"
        cls.owner = keys.pop("owner")
        cls.new = keys.pop("new")
        cls.next_key = Path(tmp.name) / "new"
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

    def handover(self):
        message = transfer_statement(self.policy["identity"], 2, self.head, self.owner, self.new)
        return sha256(message).hexdigest(), Transfer(self.new, sign_message(message, self.key, TRANSFER),
                                                    sign_message(message, self.next_key, TRANSFER))

    def test_transfer_only_new_owner_can_extend(self):
        head, change = self.handover()
        raw = json.dumps(dict(self.policy, revoked=["d"*64])).encode()
        tip, current = endorse(self.policy["identity"], 3, head, raw, self.next_key)
        _, old = endorse(self.policy["identity"], 3, head, raw, self.key)
        verified = verify_policy([self.first, change, (raw, current)], expected_head=tip, **self.control)
        self.assertIn("d"*64, verified["revoked"])
        self.assertRaises(ValueError, verify_policy, [self.first, change, (raw, old)],
                          expected_head=tip, **self.control)
        self.assertRaises(ValueError, verify_policy, [self.first, change], expected_head=tip, **self.control)

    def test_transfer_requires_both_operators(self):
        head, change = self.handover()
        for broken in (Transfer(self.new, change.release, change.release),
                       Transfer(self.new, change.acceptance, change.acceptance),
                       Transfer(self.owner, change.release, change.acceptance),
                       Transfer(self.policy["reviewers"]["audit"], change.release, change.acceptance)):
            self.assertRaises(ValueError, verify_policy, [self.first, broken], expected_head=head, **self.control)
        self.assertRaises(ValueError, verify_policy, [self.first, change, change],
                          expected_head=head, **self.control)

    def test_previously_denied_successor(self):
        head, second = self.extend(self.head, 2, [key_id(self.new)])
        message = transfer_statement(self.policy["identity"], 3, head, self.owner, self.new)
        change = Transfer(self.new, sign_message(message, self.key, TRANSFER),
                          sign_message(message, self.next_key, TRANSFER))
        self.assertRaises(ValueError, verify_policy, [self.first, second, change],
                          expected_head=sha256(message).hexdigest(), **self.control)

    def recovery(self, reason, head, version):
        msg = recovery_statement(self.policy["identity"], version, head, self.owner, self.new,
                                 reason, self.guardians)
        approvals = tuple(sign_message(msg, self.key.parent / k, RECOVERY) for k in ("first", "second"))
        return sha256(msg).hexdigest(), Recovery(self.new, reason, approvals,
                                                sign_message(msg, self.next_key, RECOVERY))

    def test_recovery_preserves_denials_and_retires_owner(self):
        previous, second = self.extend(self.head, 2, ["d"*64])
        for reason in ("lost", "compromised"):
            head, change = self.recovery(reason, previous, 3)
            entries = [self.first, second, change]
            control = dict(self.control, guardians=self.guardians)
            policy = verify_policy(entries, expected_head=head, **control)
            self.assertTrue({key_id(self.owner), "d"*64} <= policy["revoked"])
            tip, old = self.extend(head, 4, ["d"*64, "f"*64])
            self.assertRaises(ValueError, verify_policy, entries+[old], expected_head=tip, **control)
            _, sig = endorse(self.policy["identity"], 4, head, old[0], self.next_key)
            verify_policy(entries+[(old[0], sig)], expected_head=tip, **control)
            self.assertRaises(ValueError, verify_policy, entries[:-1], expected_head=head, **control)

    def test_recovery_requires_independent_authorities_and_acceptance(self):
        head, event = self.recovery("lost", self.head, 2)
        a, b = event.approvals
        for invalid in (replace(event, approvals=(a,)), replace(event, approvals=(a, a)),
                        replace(event, acceptance=b), replace(event, reason="compromised"),
                        replace(event, successor=self.guardians[0])):
            self.assertRaises(ValueError, verify_policy, [self.first, invalid], expected_head=head,
                              guardians=self.guardians, **self.control)
        for keys in ((), self.guardians[::-1], self.guardians[:1]*2, (self.owner, self.guardians[1]),
                     (self.policy["reviewers"]["audit"], self.guardians[1])):
            self.assertRaises(ValueError, verify_policy, [self.first, event], expected_head=head,
                              guardians=keys, **self.control)

    def test_recovery_rejects_revoked_guardian_and_replay(self):
        previous, second = self.extend(self.head, 2, [key_id(self.guardians[0])])
        for head, event in (self.recovery("lost", previous, 3), self.recovery("lost", self.head, 2)):
            self.assertRaises(ValueError, verify_policy, [self.first, second, event], expected_head=head,
                              guardians=self.guardians, **self.control)
