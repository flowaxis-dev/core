from pathlib import Path
import tempfile
import time
import unittest

from offline.timestamp import _verify_at, openssl, request_stamp
from test_escrow import authority, stamp


def issue_crl(path, *, revoke=False):
    """Disposable OpenSSL CA database for the software timestamp fixture."""
    index = path / "issuer.index"
    index.touch(exist_ok=True)
    (path / "ca.cnf").write_text("""[ca]
default_ca = local
[local]
database = issuer.index
certificate = root.pem
private_key = root.key
default_md = sha256
default_crl_hours = 1
""")
    args = ("ca", "-config", "ca.cnf", "-batch")
    if revoke:
        openssl(path, *args, "-revoke", "tsa.pem", "-crl_reason", "cessationOfOperation")
    openssl(path, *args, "-gencrl", "-out", "list.pem")
    return openssl(path, "crl", "-in", "list.pem", "-outform", "DER")


class RevocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        path = Path(tmp.name)
        cls.root = authority(path)
        cls.data = b"ci release receipt"
        cls.query = request_stamp(cls.data)
        cls.token = stamp(path, cls.query)
        cls.valid = issue_crl(path)
        cls.revoked = issue_crl(path, revoke=True)
        cls.observed = int(time.time())

    def verify(self, crl, observed=None):
        return _verify_at(self.data, self.token, self.root, observed=observed, query=self.query, crl=crl)

    def test_current_and_historical(self):
        self.assertEqual(self.verify(self.valid), self.verify(self.valid, self.observed))

    def test_revoked_and_expired(self):
        self.assertRaises(ValueError, self.verify, self.revoked)
        self.assertRaises(ValueError, self.verify, self.revoked, self.observed)
        self.assertRaises(ValueError, self.verify, self.valid, self.observed + 7200)

    def test_foreign_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            authority(path)
            self.assertRaises(ValueError, self.verify, issue_crl(path))
        for raw in (b"", self.valid[:-1], self.valid + self.root, self.valid[:-1]+bytes([self.valid[-1]^1])):
            self.assertRaises(ValueError, self.verify, raw)
