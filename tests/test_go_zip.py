from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile

from offline.go_zip import Candidate, REPO, receive
from offline.retention import DOMAIN, initialize, recover, retain
from offline.witness import Witness
from tools.provenance import manifest
from tools.signed_evidence import sign_message


class GoArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.path = folder / "archive.sqlite"
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            entry = zipfile.ZipInfo("bootstrap")
            entry.create_system = 3
            entry.external_attr = 0o100755 << 16
            archive.writestr(entry, b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x02\x00\xb7\x00" + bytes(44))
        self.payload = buf.getvalue()
        self.origin, self.record, self.api = self.observe(1, 90)
        self.target, self.next, self.later = self.observe(2, 110)
        self.ticket = self.origin.ticket(self.record, self.api, self.payload, 100)
        key = folder / "issuer"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "test", "-N", "", "-f", key], check=True)
        authority = key.with_suffix(".pub").read_text()
        anchor = Witness.provision(folder / "anchor.sqlite", authority, 100)
        self.policy = dict(authority=authority, witness=anchor)
        initialize(self.path)
        retain(self.path, self.ticket, self.payload, sign_message(self.ticket.message(), key, DOMAIN),
               now=100, **self.policy)

    def observe(self, run, created):
        revision = str(run) * 40
        record = manifest(dict(KIND="zip", ARCH="arm64", ZIP=sha256(self.payload).hexdigest(),
                               TREE="b"*39 + str(run), HEAD_SHA="e"*39 + str(run), CONFIG="c"*64,
                               LOCKS='{"go.mod":"' + "a"*64 + '"}', GITHUB_SHA=revision,
                               GITHUB_REPOSITORY_ID=str(REPO), GITHUB_RUN_ID=str(run),
                               GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="pull_request",
                               GITHUB_WORKFLOW_SHA=revision, PROFILE="examples/aws-lambda", CORE_SHA=revision))
        api = dict(status="completed", conclusion="success", event="pull_request",
                   path=".github/workflows/check.yml", repository={"id": REPO}, head_repository={"id": REPO},
                   id=run, run_attempt=1, head_sha=record["head"],
                   created_at=datetime.fromtimestamp(created, timezone.utc).isoformat(),
                   referenced_workflows=[dict(path="flowaxis-dev/core/.github/workflows/feature.yml", sha=revision)])
        return Candidate(run, record["head"], revision, record["tree"], "f"*40,
                         record["config"], record["locks"]), record, api

    def claim(self, target=None, record=None, api=None, now=120):
        return receive(self.path, self.ticket, self.origin, target or self.target, record or self.next,
                       api or self.later, now=now, **self.policy)

    def test_restart_and_replay(self):
        self.policy["witness"] = replace(self.policy["witness"])
        self.assertEqual(self.claim(), self.payload)
        self.assertEqual(recover(self.path, self.ticket, now=121, **self.policy), (2, 120))
        with self.assertRaises(sqlite3.IntegrityError):
            self.claim(*self.observe(3, 115))

    def test_drift_before_claim(self):
        for key in ("sha256", "config", "arch", "locks", "matrix", "core", "revision", "profile", "tree"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.claim(record=dict(self.next, **{key: "other"}))
        for change in (dict(head_repository={"id": 99}), dict(run_attempt=2), dict(conclusion="failure"),
                       dict(created_at=self.api["created_at"]), dict(referenced_workflows=[])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.claim(api=dict(self.later, **change))
        for candidate in (self.origin, replace(self.target, fixture_tree="a"*40)):
            with self.assertRaises(ValueError):
                self.claim(target=candidate)
        self.assertIsNone(recover(self.path, self.ticket, now=120, **self.policy))

    def test_origin_substitution_and_expiry(self):
        with self.assertRaises(ValueError):
            self.origin.ticket(self.record, self.api, b"wrong", 100)
        with self.assertRaises(ValueError):
            self.claim(now=100 + 86400)
        with self.assertRaises(ValueError):
            self.claim(now=109)

    def test_hosted_week_does_not_extend_private_claims(self):
        args = self.record, self.api, self.ticket.digest
        end = 90 + 7 * 86400
        self.assertEqual(self.origin.verify(*args, end - 1, hosted=True), 90)
        for now in (89, end):
            self.assertRaises(ValueError, self.origin.verify, *args, now, hosted=True)
        self.assertRaises(ValueError, self.origin.ticket, self.record, self.api, self.payload, 90 + 86400)

    def test_ineligible_before_storage(self):
        for payload in (b"fake", self.payload):
            record = dict(self.record, sha256=sha256(payload).hexdigest())
            if payload == self.payload:
                record["arch"] = "amd64"
            with self.assertRaises((ValueError, zipfile.BadZipFile)):
                self.origin.ticket(record, self.api, payload, 100)

    def test_missing_stores_do_not_reinitialize(self):
        for path in (self.path, self.policy["witness"].path):
            saved = path.rename(path.with_suffix(".saved"))
            with self.assertRaises(ValueError):
                self.claim()
            self.assertFalse(path.exists())
            saved.rename(path)
