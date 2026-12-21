"""RFC 3161 with an operator-pinned TSA root. No network or signer in this module."""
from datetime import datetime, timezone
from hashlib import sha256, sha384
from pathlib import Path
import re
import subprocess
import tempfile
import time

from offline.checkpoint import Sample
from offline.guard import LEASE, SKEW

POLICY = "1.3.6.1.4.1.32473.1"


def openssl(directory, *args):
    result = subprocess.run(["openssl", *args], cwd=directory, capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError("OpenSSL rejected timestamp operation")
    return result.stdout


def _digest(message, algorithm):
    if algorithm not in ("sha256", "sha384"):
        raise ValueError("unsupported timestamp digest")
    return (sha384 if algorithm == "sha384" else sha256)(message).hexdigest()


def verify_stamp(message, response, root, *, query=None, algorithm="sha256"):
    """Live verification always uses current certificate validity."""
    return _verify_at(message, response, root, query=query, observed=None, algorithm=algorithm)


def _verify_at(message, response, root, *, observed, query=None, crl=None, algorithm="sha256"):
    if not 0 < len(response) <= 65536 or root.count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise ValueError("invalid timestamp inputs")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        if crl is not None:
            if type(crl) is not bytes or not 0 < len(crl) <= 256 * 1024:
                raise ValueError("invalid CRL size")
            # Accept one DER list only. Never append untrusted PEM text to a CA file.
            (directory / "status.der").write_bytes(crl)
            convert = ("crl", "-inform", "DER", "-in", "status.der", "-outform")
            if openssl(tmp, *convert, "DER") != crl:
                raise ValueError("unexpected CRL encoding")
            root = root.rstrip() + b"\n" + openssl(tmp, *convert, "PEM")
        (directory / "root.pem").write_bytes(root)
        (directory / "response.tsr").write_bytes(response)
        verify = ("ts", "-verify", "-CAfile", "root.pem", "-in", "response.tsr")
        if crl is not None:
            verify += ("-crl_check",)
        if observed is not None:
            if type(observed) is not int or observed <= 0:
                raise ValueError("invalid observation time")
            verify += ("-attime", str(observed))
        openssl(tmp, *verify, "-digest", _digest(message, algorithm))
        if query is not None:
            (directory / "request.tsq").write_bytes(query)
            openssl(tmp, *verify, "-queryfile", "request.tsq")
        report = openssl(tmp, "ts", "-reply", "-in", "response.tsr", "-text").decode("ascii")
    if f"Hash Algorithm: {algorithm}" not in report.splitlines():
        raise ValueError("unexpected timestamp digest")
    if f"Policy OID: {POLICY}" not in report.splitlines():
        raise ValueError("unexpected timestamp policy")
    match = re.search(r"^Time stamp: (\w{3} +\d+ \d\d:\d\d:\d\d)(?:\.\d+)? (\d{4}) GMT$",
                      report, re.MULTILINE)
    if not match:
        raise ValueError("missing UTC timestamp")
    value = datetime.strptime(" ".join(match.groups()), "%b %d %H:%M:%S %Y")
    return int(value.replace(tzinfo=timezone.utc).timestamp())


class TimeRequest:
    """One fresh query per sample. The supervisor supplies the separate UTC reference."""
    def __init__(self, identity, root):
        if not re.fullmatch("[0-9a-f]{64}", identity):
            raise ValueError("invalid time scope")
        self.message = ("flowaxis-offline-clock-v2/" + identity).encode()
        self.root = root
        self.query = request_stamp(self.message)
        self.start = time.monotonic()
        self.used = False

    def accept(self, response, reference):
        if self.used:
            raise ValueError("time query already consumed")
        self.used = True
        epoch = verify_stamp(self.message, response, self.root, query=self.query)
        if not 0 <= time.monotonic() - self.start <= SKEW or abs(reference.now() - epoch) > SKEW:
            raise ValueError("late or divergent UTC evidence")
        deadline = reference.start + LEASE
        if reference.deadline is not None:
            deadline = min(deadline, reference.deadline)
        return Sample(epoch, deadline=deadline)


def request_stamp(message, *, algorithm="sha256"):
    with tempfile.TemporaryDirectory() as tmp:
        return openssl(tmp, "ts", "-query", "-" + algorithm, "-digest", _digest(message, algorithm),
                       "-tspolicy", POLICY, "-cert")
