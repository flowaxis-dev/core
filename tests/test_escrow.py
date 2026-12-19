from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from offline.checkpoint import Sample
from offline.escrow import DOMAIN, Final, recover_final, deposit, read_copy
from offline.timestamp import POLICY, TimeRequest, openssl, request_stamp, verify_stamp
from tools.signed_evidence import sign_message


def authority(path, *, digest="sha256"):
    """Disposable local TSA. Keep its private material in the test directory only."""
    args = ("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes")
    openssl(path, *args, "-x509", "-days", "2", "-subj", "/CN=Test Root",
            "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", "root.key", "-out", "root.pem")
    openssl(path, *args, "-subj", "/CN=Test TSA", "-keyout", "tsa.key", "-out", "tsa.csr")
    (path / "extensions").write_text("basicConstraints=critical,CA:FALSE\n"
                                     "keyUsage=critical,digitalSignature\n"
                                     "extendedKeyUsage=critical,timeStamping\n")
    openssl(path, "x509", "-req", "-in", "tsa.csr", "-CA", "root.pem", "-CAkey", "root.key",
            "-set_serial", "2", "-days", "1", "-extfile", "extensions", "-out", "tsa.pem")
    (path / "serial").write_text("01\n")
    (path / "tsa.cnf").write_text(f"""[tsa]
default_tsa = signer
[signer]
serial = serial
signer_cert = tsa.pem
signer_key = tsa.key
signer_digest = {digest}
default_policy = {POLICY}
digests = {digest}
ordering = no
tsa_name = yes
ess_cert_id_chain = no
ess_cert_id_alg = sha256
""")
    return (path / "root.pem").read_bytes()


def stamp(path, request):
    (path / "query").write_bytes(request)
    return openssl(path, "ts", "-reply", "-config", "tsa.cnf", "-queryfile", "query")


class EscrowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        cls.root = authority(cls.path)
        cls.record = Final("1"*64, "2"*64, "3"*64, int(time.time())-1, 6)
        cls.stamp = stamp(cls.path, request_stamp(cls.record.message()))
        cls.keys = {}
        cls.copies = []
        for name in "abc":
            key = cls.path / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "fixture",
                            "-f", str(key)], check=True)
            cls.keys[name] = key.with_suffix(".pub").read_text()
            cls.copies.append(cls.vote(name, cls.record, cls.stamp))

    @classmethod
    def vote(cls, name, record, token):
        return name, record, token, sign_message(record.statement(token), cls.path / name, DOMAIN)

    def recover(self, copies):
        return recover_final(self.record.identity, copies, custodians=self.keys, root=self.root)

    def test_any_two_without_supervisor(self):
        for missing in range(3):
            self.assertEqual(self.recover(self.copies[:missing]+self.copies[missing+1:]), self.record)

    def test_quorum_and_alias(self):
        self.assertRaises(ValueError, self.recover, self.copies[:1])
        self.assertRaises(ValueError, self.recover, self.copies[:1]*2)
        self.assertRaises(ValueError, recover_final, self.record.identity, self.copies[:2],
                          custodians=dict(self.keys, c=self.keys["a"].strip()+" alias"), root=self.root)

    def test_conflict_and_rebinding(self):
        other = replace(self.record, tip="4"*64)
        self.assertRaises(ValueError, self.recover, self.copies[:2]+[self.vote("c", other, self.stamp)])
        self.assertRaises(ValueError, self.recover, [self.vote(k, other, self.stamp) for k in "ab"])

    def test_wrong_root_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertRaises(ValueError, verify_stamp, self.record.message(), self.stamp, authority(Path(tmp)))
        self.assertRaises(ValueError, verify_stamp, self.record.message(), self.stamp[:-8], self.root)

    def test_nonce_and_one_use(self):
        first = TimeRequest(self.record.identity, self.root)
        second = TimeRequest(self.record.identity, self.root)
        response = stamp(self.path, first.query)
        ref = Sample(int(time.time()))
        self.assertRaises(ValueError, second.accept, response, ref)
        self.assertLessEqual(abs(first.accept(response, ref).now()-ref.now()), 5)
        self.assertRaises(ValueError, first.accept, response, ref)

    def test_late_or_wrong_time(self):
        for delta, delay in ((60, 0), (0, 6)):
            request = TimeRequest(self.record.identity, self.root)
            response = stamp(self.path, request.query)
            with patch("offline.timestamp.time.monotonic", return_value=request.start+delay):
                self.assertRaises(ValueError, request.accept, response, Sample(int(time.time())+delta))

    def test_exclusive_storage_and_cold_recovery(self):
        copies = []
        for name in "ac":
            vault = self.path / ("vault-" + name)
            vault.mkdir()
            args = vault, self.record, self.stamp, self.path / name
            path = deposit(*args, root=self.root)
            self.assertRaises(FileExistsError, deposit, *args, root=self.root)
            copies.append(read_copy(name, path))
        self.assertEqual(self.recover(copies), self.record)

    def test_timestamp_must_follow_checkpoint(self):
        future = replace(self.record, floor=int(time.time())+3600)
        token = stamp(self.path, request_stamp(future.message()))
        self.assertRaises(ValueError, deposit, self.path, future, token, self.path / "a", root=self.root)
        self.assertFalse((self.path / (future.identity+".final")).exists())

    def test_certification_never_renews_reference(self):
        request = TimeRequest(self.record.identity, self.root)
        response = stamp(self.path, request.query)
        ref = Sample(int(time.time()), deadline=time.monotonic()+4)
        certified = request.accept(response, ref)
        with patch("time.monotonic", return_value=ref.deadline):
            self.assertRaises(ValueError, certified.now)
