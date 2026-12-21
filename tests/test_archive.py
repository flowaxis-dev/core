from dataclasses import replace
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
from offline import reconciliation, references
from offline.renewal import Seal, replay, review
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
        for name in "abcdefghijklm":
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test",
                            "-f", str(path / name)], check=True)
            keys[name] = (path / (name + ".pub")).read_text()
        cls.operator = keys["g"]
        cls.reference_keys = keys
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

    def reviewed(self, head="b"*64):
        return review(self.data, self.approvals, trust=self.control, policy_head=head)

    def test_independent_renewal_and_historical_replay(self):
        original = self.reviewed()
        current = original
        seals, roots = [], []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                root = authority(path)
                seal = issue_seal(path, current, root)
                current = current.append(root, seal)
                seals.append(seal)
                roots.append(root)
        with patch("offline.renewal.time.time", return_value=current.epoch + 3*86400):
            result = replay(original, seals, roots=roots, expected_head=current.head)
            self.assertEqual(result.version, 2)
            self.assertRaises(ValueError, original.append, roots[0], seals[0])
        for chain, pins in ((seals[:1], roots[:1]), (seals, roots[:1]), (seals[::-1], roots),
                            (seals, roots[::-1]), (seals[:1]*2, roots[:1]*2)):
            self.assertRaises(ValueError, replay, original, chain, roots=pins, expected_head=current.head)
        self.assertRaises(ValueError, replay, self.reviewed("c"*64), seals,
                          roots=roots, expected_head=current.head)

    def test_migration_covers_legacy_bytes_and_forbids_downgrade(self):
        original = self.reviewed()
        current = original
        roots, seals = [], []
        for algorithm in ("sha256", "sha384", "sha384"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                root = authority(path, digest=algorithm)
                seal = issue_seal(path, current, root, algorithm)
                current = current.append(root, seal)
                roots.append(root)
                seals.append(seal)
        self.assertEqual(len(current.head), 96)
        self.assertEqual(current, replay(original, seals, roots=roots, expected_head=current.head))
        self.assertRaises(ValueError, current.request, root, "sha256")
        self.assertRaises(ValueError, current.request, root, "unknown")
        self.assertRaises(ValueError, replay, replace(original, coverage="0"*96), seals,
                          roots=roots, expected_head=current.head)
        seals[1] = replace(seals[1], algorithm="sha256")
        self.assertRaises(ValueError, replay, original, seals, roots=roots, expected_head=current.head)

    def test_detached_reference_custody(self):
        current = self.reviewed()
        records, roots, seals = [], [], []
        previous = ""
        for digest in ("sha256", "sha384"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                root = authority(path, digest=digest)
                seal = issue_seal(path, current, root, digest)
                current = current.append(root, seal)
                msg = references.statement(self.record.identity, "b"*64, previous, current)
                records.append((msg, sign_message(msg, self.path / "g", references.DOMAIN)))
                roots.append(root)
                seals.append(seal)
                previous = references.receipt(msg)

        def inspect(**changes):
            args = dict(trust=self.control, policy_head="b"*64, roots=roots, seals=seals,
                        records=records, operator=self.operator, expected_receipt=previous)
            return references.inspect_references(self.data, self.approvals, **dict(args, **changes))

        self.assertEqual(current, inspect())
        keys = self.reference_keys
        guardians = (keys["h"], keys["i"])
        identity = self.record.identity
        head = "b"*64
        first = references.checkpoint(identity, head, 1, "", keys["g"], guardians, records[0][0])
        witness = self.path / "j"
        initial = (None, sign_message(first, witness, references.CUSTODY))
        prior = references.receipt(first)
        for reason in ("planned", "lost", "compromised"):
            mandate = references.handover(identity, head, 2, prior, keys["g"], keys["k"], reason, guardians)
            accept = sign_message(mandate, self.path / "k", references.HANDOVER)
            if reason == "planned":
                release = sign_message(mandate, self.path / "g", references.HANDOVER)
                change = references.Transfer(keys["k"], release, accept)
            else:
                approvals = tuple(sign_message(mandate, self.path / k, references.HANDOVER) for k in "hi")
                change = references.Recovery(keys["k"], reason, approvals, accept)
            body = references.checkpoint(identity, head, 2, prior, keys["k"], guardians, msg, mandate)
            proof = sign_message(body, witness, references.CUSTODY)
            custody = references.Custody(keys["j"], guardians, (initial, (change, proof)))
            tip = references.receipt(body)
            updated = [records[0], (msg, sign_message(msg, self.path / "k", references.DOMAIN))]
            self.assertEqual(current, inspect(records=updated, custody=custody, expected_receipt=tip))
            self.assertRaises(ValueError, inspect, custody=custody, expected_receipt=tip)
        history = dict(trust=self.control, policy_head=head, operator=self.operator, custody=custody,
                       expected_receipt=tip, roots=roots, seals=seals, records=updated,
                       keepers=(keys["l"], keys["m"]))
        body = reconciliation.deposit(self.data, self.approvals, **history)
        copies = [(body, sign_message(body, self.path / k, reconciliation.DOMAIN)) for k in "lm"]
        report = reconciliation.reconcile(self.data, self.approvals, **history, copies=copies,
                                           expected_deposit=references.receipt(body),
                                           unavailable=("witness", "operator"))
        self.assertEqual(report.unavailable, (("operator", key_id(keys["k"])), ("witness", key_id(keys["j"]))))
        self.assertEqual(report.archive_head, current.head)
        self.assertRaises(ValueError, inspect, records=updated)
        self.assertRaises(ValueError, inspect, records=updated, custody=custody, expected_receipt=prior)
        self.assertRaises(ValueError, inspect, expected_receipt=tip)
        for changes in (dict(records=records[::-1]), dict(roots=roots[::-1]),
                        dict(operator=self.reviewers["d"]), dict(operator=self.custodians["a"]),
                        dict(roots=roots[:1], seals=seals[:1], records=records[:1]),
                        dict(records=[(msg, records[0][1])]), dict(expected_receipt="0"*96)):
            self.assertRaises(ValueError, inspect, **changes)

    def test_original_authority_cannot_seal_archive(self):
        archive = self.reviewed()
        seal = issue_seal(self.path, archive, self.root)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            archive.append(self.root, seal)

    def test_archive_requires_complete_status_and_matching_request(self):
        archive = self.reviewed()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            root = authority(path)
            seal = issue_seal(path, archive, root)
            for bad in (replace(seal, crl=b""), replace(seal, reply=b"invalid"),
                        replace(seal, query=archive.request(root)), replace(seal, epoch=seal.epoch+60),
                        replace(seal, epoch=seal.epoch-1)):
                self.assertRaises(ValueError, archive.append, root, bad)
            self.assertRaises(ValueError, replace(archive, epoch=seal.epoch+1).append, root, seal)

    def test_expired_status_blocks_renewal(self):
        archive = self.reviewed()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            root = authority(path)
            first = issue_seal(path, archive, root)
            current = archive.append(root, first)
            late = replace(first, epoch=first.epoch+7200)
            with patch("offline.renewal.time.time", return_value=late.epoch), patch.object(
                    Seal, "check", autospec=True, side_effect=Seal.check) as check:
                self.assertRaises(ValueError, current.append, root, late)
                check.assert_called_once_with(first, archive._message(root), root, late.epoch)


def issue_seal(path, archive, root, algorithm="sha256"):
    crl = issue_crl(path)
    request, reply = issue_status(path)
    query = archive.request(root, algorithm)
    token = stamp(path, query)
    epoch = verify_stamp(archive._message(root, algorithm), token, root, query=query, algorithm=algorithm)
    return Seal(epoch, query, token, crl, request, reply, algorithm)
