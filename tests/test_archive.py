from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from offline.archive import attest, inspect_history, pack, load_trust
from offline.escrow import Final, DOMAIN as FINAL_DOMAIN
from offline.timestamp import TimeRequest, _verify_at, request_stamp, verify_stamp
from offline.witness import key_id
from tools.signed_evidence import sign_message
from test_escrow import authority, stamp
from test_revocation import issue_crl
from test_ocsp import delegate, issue_status


class HistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        path = cls.path = Path(temp.name)
        cls.root = authority(path)
        cls.record = Final("a"*64, "b"*64, "c"*64, int(time.time())-1, 6)
        clock = TimeRequest(cls.record.identity, cls.root)
        response = stamp(path, clock.query)
        cls.token = stamp(path, request_stamp(cls.record.message()))
        keys = {}
        for name in "abcdef":
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test",
                            "-f", str(path / name)], check=True)
            keys[name] = (path / (name + ".pub")).read_text()
        cls.custodians = {k: keys[k] for k in "abc"}
        cls.reviewers = {k: keys[k] for k in "def"}
        copies = [(k, cls.record, cls.token, sign_message(cls.record.statement(cls.token),
                   path / k, FINAL_DOMAIN)) for k in "abc"]
        policy = json.dumps(dict(custodians=cls.custodians, root=cls.root.decode(),
                                 query=sha256(clock.query).hexdigest(),
                                 utc=verify_stamp(clock.message, response, cls.root, query=clock.query),
                                 sealed=verify_stamp(cls.record.message(), cls.token, cls.root))).encode()
        cls.crl = issue_crl(path)
        cls.ocsp = issue_status(path)
        cls.data = pack(policy, clock.query, response, copies, crl=cls.crl, ocsp=cls.ocsp)
        cert = delegate(path)
        cls.delegated = pack(policy, clock.query, response, copies, crl=cls.crl,
                             ocsp=issue_status(path, signer="delegate"), responder=cert)
        pin = sha256(policy).hexdigest()
        cls.control = dict(identity=cls.record.identity, policy_pin=pin,
                           evidence_pin=sha256(cls.data).hexdigest(), reviewers=cls.reviewers, revoked=set())
        cls.approvals = [(name, *attest(cls.data, cls.record.identity, pin, path / name)) for name in "def"]

    def inspect(self, approvals=None, **overrides):
        return inspect_history(self.data, self.approvals if approvals is None else approvals,
                               **dict(self.control, **overrides))

    def test_expired_at_future_date_but_verified_at_signed_observation(self):
        future = int(time.time()) + 3*86400
        self.assertRaises(ValueError, _verify_at, self.record.message(), self.token, self.root, observed=future)
        with patch("offline.archive.time.time", return_value=future):
            report = self.inspect(self.approvals[:2])
            self.assertEqual(report.tip, self.record.tip)
            self.assertLess(report.checked, future)
            self.assertEqual(report.revocation_evidence, sha256(self.crl).hexdigest())
            self.assertEqual(report.ocsp_sha256, sha256(self.ocsp[1]).hexdigest())
            self.assertFalse(hasattr(report, "grant"))

    def test_insufficient_duplicate_or_revoked(self):
        for approvals in (self.approvals[:1], self.approvals[:1]*2):
            self.assertRaises(ValueError, self.inspect, approvals)
        for key in (self.reviewers["e"], self.custodians["a"]):
            self.assertRaises(ValueError, self.inspect, revoked={key_id(key)})
        self.assertEqual(self.inspect(self.approvals[:2], revoked={key_id(self.reviewers["f"])}).tip,
                         self.record.tip)

    def test_alias_and_role_separation(self):
        for key in (self.custodians["a"], self.reviewers["d"].strip()+" alias"):
            self.assertRaises(ValueError, self.inspect, self.approvals[:2], reviewers=dict(self.reviewers, f=key))

    def test_manifest_policy_and_scope_pins(self):
        for field in ("policy_pin", "identity", "evidence_pin"):
            self.assertRaises(ValueError, self.inspect, **{field: "0"*64})
        self.assertRaises(ValueError, inspect_history, self.data + b" ", self.approvals, **self.control)
        self.assertRaises(ValueError, attest, self.data, self.record.identity, "0"*64, self.path / "d")

    def test_modified_observation_and_wrong_signature_domain(self):
        name, epoch, sig = self.approvals[0]
        for changed in ((name, epoch-1, sig), (name, epoch, self.approvals[1][2]),
                        (name, epoch, sign_message(b"other", self.path/name, FINAL_DOMAIN))):
            self.assertRaises(ValueError, self.inspect, [changed, self.approvals[1]])

    def test_independent_review_policy(self):
        raw = json.dumps(dict(self.control, revoked=[])).encode()
        expected = dict(expected_pin=sha256(raw).hexdigest(), identity=self.record.identity)
        self.assertEqual(load_trust(raw, **expected), self.control)
        alternate = json.dumps(dict(self.control, revoked=[key_id(self.reviewers["d"])])).encode()
        self.assertRaises(ValueError, load_trust, alternate, **expected)
        self.assertRaises(ValueError, load_trust, raw, expected_pin=sha256(raw).hexdigest(), identity="0"*64)

    def test_missing_or_replaced_crl(self):
        fields = json.loads(self.data)
        legacy = json.dumps(fields[:4]).encode()
        with self.assertRaisesRegex(ValueError, "without CRL"):
            attest(legacy, self.record.identity, self.control["policy_pin"], self.path / "d")
        fields[4] = ""
        changed = json.dumps(fields).encode()
        self.assertRaises(ValueError, inspect_history, changed, self.approvals, **self.control)
        self.assertRaises(ValueError, attest, changed, self.record.identity, self.control["policy_pin"],
                          self.path / "d")

    def test_ocsp_cannot_be_stripped_or_replaced(self):
        fields = json.loads(self.data)
        for removed in (fields[:5], fields[:6], fields[:6]+[""]):
            raw = json.dumps(removed).encode()
            self.assertRaises(ValueError, attest, raw, self.record.identity, self.control["policy_pin"],
                              self.path / "d")
            self.assertRaises(ValueError, inspect_history, raw, self.approvals, **self.control)

    def test_delegate_replay_and_stripping(self):
        pin = self.control["policy_pin"]
        approvals = [(k, *attest(self.delegated, self.record.identity, pin, self.path / k)) for k in "de"]
        control = dict(self.control, evidence_pin=sha256(self.delegated).hexdigest())
        report = inspect_history(self.delegated, approvals, **control)
        self.assertNotEqual(report.ocsp_sha256, "unavailable")
        stripped = json.dumps(json.loads(self.delegated)[:-1]).encode()
        self.assertRaises(ValueError, attest, stripped, self.record.identity, pin, self.path / "d")
