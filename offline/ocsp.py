"""Issuer and delegated OCSP evidence for the single-certificate software TSA profile."""
from datetime import datetime, timezone
from pathlib import Path
import re
import tempfile
import time

from offline.timestamp import openssl


def _cert_ids(report):
    return re.findall(r"Certificate ID:\s+Hash Algorithm: sha256\s+"
                      r"Issuer Name Hash: ([0-9A-F]{64})\s+"
                      r"Issuer Key Hash: ([0-9A-F]{64})\s+Serial Number: ([0-9A-F]+)", report)


def _date(report, field):
    dates = re.findall(r"^\s*" + field + r": (.+) GMT$", report, re.MULTILINE)
    if len(dates) != 1:
        raise ValueError("missing or ambiguous OCSP time")
    value = datetime.strptime(dates[0], "%b %d %H:%M:%S %Y")
    return int(value.replace(tzinfo=timezone.utc).timestamp())


def _leaf(directory, stamp):
    (directory / "stamp.tsr").write_bytes(stamp)
    openssl(directory, "ts", "-reply", "-in", "stamp.tsr", "-token_out", "-out", "stamp.der")
    certs = openssl(directory, "pkcs7", "-inform", "DER", "-in", "stamp.der", "-print_certs")
    if certs.count(b"-----BEGIN CERTIFICATE-----") != 1:
        raise ValueError("expected a single embedded TSA signer")
    return certs


def _delegate(directory, certificate, crl, epoch):
    if not crl or not 0 < len(certificate) <= 16384:
        raise ValueError("missing CRL or invalid responder certificate")
    (directory / "signer.der").write_bytes(certificate)
    convert = ("x509", "-inform", "DER", "-in", "signer.der", "-outform")
    if openssl(directory, *convert, "DER") != certificate:
        raise ValueError("noncanonical responder certificate")
    (directory / "signer.pem").write_bytes(openssl(directory, *convert, "PEM"))
    (directory / "issuer.crl").write_bytes(crl)
    # Check the delegate against the same issuer list as the timestamp signer.
    openssl(directory, "verify", "-CAfile", "root.pem", "-no-CApath", "-no-CAstore",
            "-attime", str(epoch), "-crl_check", "-CRLfile", "issuer.crl", "signer.pem")
    return "signer.pem"


def verify_status(root, stamps, query, response, *, observed, responder=None, crl=None):
    """Call after the signed timestamp chains and CRL have been verified."""
    if not 0 < len(query) <= 8192 or not 0 < len(response) <= 65536:
        raise ValueError("invalid OCSP size")
    epoch = int(time.time()) if observed is None else observed
    if type(epoch) is not int or epoch <= 0:
        raise ValueError("invalid OCSP observation")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        first, *others = stamps
        leaf = _leaf(directory, first)
        if any(leaf != _leaf(directory, stamp) for stamp in others):
            raise ValueError("timestamp signers differ")
        for name, data in (("root.pem", root), ("tsa.pem", leaf), ("query.der", query), ("reply.der", response)):
            (directory / name).write_bytes(data)
        reference = openssl(tmp, "ocsp", "-issuer", "root.pem", "-sha256", "-cert", "tsa.pem",
                            "-req_text", "-reqout", "reference.der").decode("ascii")
        # Only the selected signer may verify the reply. OpenSSL checks OCSP signing authorization.
        signer = "root.pem" if responder is None else _delegate(directory, responder, crl, epoch)
        report = openssl(tmp, "ocsp", "-reqin", "query.der", "-respin", "reply.der",
                         "-req_text", "-resp_text", "-CAfile", "root.pem", "-no-CApath", "-no-CAstore",
                         "-no_intern", "-verify_other", signer, "-attime", str(epoch),
                         "-respout", "verified.der").decode("ascii")
        if (directory / "verified.der").read_bytes() != response:
            raise ValueError("noncanonical OCSP response")
    expected = _cert_ids(reference)
    nonces = re.findall(r"OCSP Nonce:\s+([0-9A-F]+)", report)
    if (len(expected) != 1 or report.count("Certificate ID:") != 2 or _cert_ids(report) != expected*2
            or len(nonces) != 2 or nonces[0] != nonces[1]
            or re.findall(r"Cert Status: (\w+)", report) != ["good"]):
        raise ValueError("unconfirmed TSA status")
    start = _date(report, "This Update")
    produced = _date(report, "Produced At")
    end = _date(report, "Next Update")
    if not start <= produced <= epoch < end or end-start > 86400:
        raise ValueError("OCSP response outside observation window")
