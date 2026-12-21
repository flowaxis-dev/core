from pathlib import Path
import tempfile
import time
import unittest

from offline.ocsp import verify_status
from offline.timestamp import openssl, request_stamp
from test_revocation import issue_crl
from test_escrow import authority, stamp


def delegate(path, usage="OCSPSigning"):
    openssl(path, "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-subj", "/CN=Responder", "-keyout", "delegate.key", "-out", "delegate.csr")
    (path / "usage").write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                                f"extendedKeyUsage=critical,{usage}\n")
    openssl(path, "x509", "-req", "-in", "delegate.csr", "-CA", "root.pem", "-CAkey", "root.key",
            "-set_serial", "3", "-days", "1", "-extfile", "usage", "-out", "delegate.pem")
    return openssl(path, "x509", "-in", "delegate.pem", "-outform", "DER")


def issue_status(path, *, signer="root", status="good", target="tsa.pem", minutes=60):
    index = path / "ocsp.index"
    entry = {"good": "V\t300101000000Z\t\t02\tunknown\t/CN=Test TSA\n",
             "unknown": "", "revoked": "R\t300101000000Z\t240101000000Z\t02\tunknown\t/CN=Test TSA\n"}
    index.write_text(entry[status])
    openssl(path, "ocsp", "-issuer", "root.pem", "-sha256", "-cert", target, "-reqout", "query.der")
    openssl(path, "ocsp", "-index", "ocsp.index", "-rsigner", signer+".pem", "-rkey", signer+".key",
            "-CA", "root.pem", "-reqin", "query.der", "-nmin", str(minutes), "-respout", "reply.der")
    return (path / "query.der").read_bytes(), (path / "reply.der").read_bytes()


class OcspTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name)
        cls.root = authority(cls.path)
        cls.stamps = tuple(stamp(cls.path, request_stamp(m)) for m in (b"clock", b"artifact"))
        cls.query, cls.reply = issue_status(cls.path)
        cls.now = int(time.time())

    def verify(self, pair, observed=None):
        verify_status(self.root, self.stamps, *pair, observed=observed)

    def test_valid_live_and_historical(self):
        self.verify((self.query, self.reply))
        self.verify((self.query, self.reply), self.now)

    def test_non_good_and_wrong_target(self):
        for status in ("revoked", "unknown"):
            self.assertRaises(ValueError, self.verify, issue_status(self.path, status=status))
        self.assertRaises(ValueError, self.verify, issue_status(self.path, target="root.pem"))

    def test_stale_future_and_excessive_lifetime(self):
        for observed in (self.now-100, self.now+3700):
            self.assertRaises(ValueError, self.verify, (self.query, self.reply), observed)
        self.assertRaises(ValueError, self.verify, issue_status(self.path, minutes=1500))

    def test_substitution(self):
        query, _ = issue_status(self.path)
        self.assertRaises(ValueError, self.verify, (query, self.reply))
        for reply in (b"", self.reply[:-5], self.reply + b"extra"):
            self.assertRaises(ValueError, self.verify, (self.query, reply))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            authority(path)
            self.assertRaises(ValueError, self.verify, issue_status(path))

    def test_delegated_signer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            root = authority(path)
            stamps = tuple(stamp(path, request_stamp(m)) for m in (b"clock", b"artifact"))
            cert = delegate(path)
            pair = issue_status(path, signer="delegate")
            crl = issue_crl(path)
            now = int(time.time())
            verify_status(root, stamps, *pair, observed=now, responder=cert, crl=crl)
            for bad, status in ((None, crl), (cert, None), (cert+b"extra", crl), (cert, b"bad")):
                self.assertRaises(ValueError, verify_status, root, stamps, *pair,
                                  observed=now, responder=bad, crl=status)
            openssl(path, "ca", "-config", "ca.cnf", "-batch", "-revoke", "delegate.pem")
            self.assertRaises(ValueError, verify_status, root, stamps, *pair,
                              observed=None, responder=cert, crl=issue_crl(path))

    def test_wrong_delegation_purpose(self):
        cert = delegate(self.path, "clientAuth")
        pair = issue_status(self.path, signer="delegate")
        self.assertRaises(ValueError, verify_status, self.root, self.stamps, *pair,
                          observed=None, responder=cert, crl=issue_crl(self.path))
