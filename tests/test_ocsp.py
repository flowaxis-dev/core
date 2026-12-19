from pathlib import Path
import tempfile
import time
import unittest

from offline.ocsp import verify_status
from offline.timestamp import openssl, request_stamp
from test_escrow import authority, stamp


def issue_status(path, *, status="good", target="tsa.pem", minutes=60):
    index = path / "ocsp.index"
    entry = {"good": "V\t300101000000Z\t\t02\tunknown\t/CN=Test TSA\n",
             "unknown": "", "revoked": "R\t300101000000Z\t240101000000Z\t02\tunknown\t/CN=Test TSA\n"}
    index.write_text(entry[status])
    openssl(path, "ocsp", "-issuer", "root.pem", "-sha256", "-cert", target, "-reqout", "query.der")
    openssl(path, "ocsp", "-index", "ocsp.index", "-rsigner", "root.pem", "-rkey", "root.key",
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
