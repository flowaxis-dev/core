from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from tools.custody import LIFETIME, Origin, claim, inspect_bundle, seal
from tools.signed_evidence import NAMESPACE, sign_message


class CustodyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name)
        self.root = shutil.copytree(Path("examples/aws-python"), self.store / "sample")
        self.origin = Origin(42, "a"*40, "b"*40, "c"*40, 71, 1, "v1.0.0", "aws-python", "prod")
        self.key = self.store / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "fixture", "-N", "", "-f", str(self.key)],
                       check=True)
        self.artifact = self.store / "app.zip"
        with zipfile.ZipFile(self.artifact, "x") as archive:
            info = zipfile.ZipInfo("handler.py")
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, (self.root / "app/handler.py").read_bytes())
        self.digest = sha256(self.artifact.read_bytes()).hexdigest()
        self.path, receipt = self.issue(self.origin)
        self.policy = dict(receipt=receipt, now=110, trusted_key=self.key.with_suffix(".pub").read_text())
        self.ledger = self.store / "ledger.sqlite"

    def issue(self, origin):
        return seal(self.store, origin, self.root, self.artifact, build_digest=self.digest, private_key=self.key, now=100)

    def test_immutable_slot_and_preseal_drift(self):
        with self.assertRaises(FileExistsError):
            self.issue(self.origin)
        self.artifact.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "before signing"):
            self.issue(replace(self.origin, run=99))
        record, payload = inspect_bundle(self.path, self.origin, self.root, **self.policy)
        self.assertEqual(record["subject"], self.digest)
        self.assertEqual(sha256(payload).hexdigest(), self.digest)

    def test_wrong_origin_or_policy(self):
        changes = dict(repository_id=43, revision="d"*40, tree="e"*40, executor="f"*40, run=72,
                       version="v1.0.1", attempt=2, destination="hom", profile="aws-ecs")
        for key, value in changes.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                inspect_bundle(self.path, replace(self.origin, **{key: value}), self.root, **self.policy)
        for bad in (dict(now=99), dict(now=100+LIFETIME), dict(receipt="0"*64), dict(trusted_key="bad")):
            with self.assertRaises(ValueError):
                inspect_bundle(self.path, self.origin, self.root, **{**self.policy, **bad})
        (self.root / "infra/main.tf").write_text("changed")
        with self.assertRaises(ValueError):
            inspect_bundle(self.path, self.origin, self.root, **self.policy)

    def test_corruption_and_wrong_signature_domain(self):
        with zipfile.ZipFile(self.path) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        wrong = sign_message(files["origin.json"], self.key, NAMESPACE)
        for name, content in [("origin.json", b"{}"), ("origin.sig", wrong),
                              ("artifact", b"wrong"), ("extra", b"x")]:
            path = self.store / "substituted"
            with zipfile.ZipFile(path, "w") as archive:
                for key, data in {**files, name: content}.items():
                    archive.writestr(key, data)
            with self.subTest(name=name), self.assertRaises(ValueError):
                claim(path, self.origin, self.root, ledger=self.ledger, consumer_run=90, **self.policy)
        self.assertFalse(self.ledger.exists())

    def test_one_consumer_across_restarts_and_attempts(self):
        def take(run):
            try:
                claim(self.path, self.origin, self.root, ledger=self.ledger, consumer_run=run, **self.policy)
                return "accepted"
            except ValueError as error:
                return str(error)

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(take, (91, 92)), ["accepted", "replayed artifact"])
        self.assertEqual(take(93), "replayed artifact")
        retry = replace(self.origin, attempt=2)
        path, receipt = self.issue(retry)
        with self.assertRaisesRegex(ValueError, "replayed"):
            claim(path, retry, self.root, ledger=self.ledger, consumer_run=94, **{**self.policy, "receipt": receipt})
