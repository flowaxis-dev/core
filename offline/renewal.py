"""Detached timestamps for already reviewed software delivery archives."""
from dataclasses import dataclass
from hashlib import sha256, sha384
import json
from pathlib import Path
import re
import tempfile
import time

from offline.archive import _decode, inspect_history
from offline.guard import SKEW
from offline.ocsp import _leaf, verify_status
from offline.timestamp import _verify_at, openssl, request_stamp

DOMAIN = "flowaxis-ci-archive-v1"


def _encode(*items):
    return json.dumps([DOMAIN, *items], separators=(",", ":")).encode("ascii")


def _keys(root, token):
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        keys = set()
        for cert in (root, _leaf(directory, token)):
            (directory / "cert.pem").write_bytes(cert)
            keys.add(openssl(tmp, "x509", "-in", "cert.pem", "-pubkey", "-noout"))
        if len(keys) != 2:
            raise ValueError("separate issuer and signer required")
        return frozenset(keys)


@dataclass(frozen=True)
class Seal:
    epoch: int
    query: bytes
    token: bytes
    crl: bytes
    request: bytes
    reply: bytes
    algorithm: str = "sha256"

    def check(self, message, root, observed):
        if not self.crl or not 0 < len(self.query) <= 8192:
            raise ValueError("missing archive status or request")
        epoch = _verify_at(message, self.token, root, query=self.query, crl=self.crl, observed=observed,
                           algorithm=self.algorithm)
        if epoch != self.epoch:
            raise ValueError("unexpected archive timestamp")
        verify_status(root, (self.token,), self.request, self.reply, observed=observed)


@dataclass(frozen=True)
class Archive:
    head: str
    epoch: int
    source_keys: frozenset
    coverage: str
    version: int = 0
    last: tuple = ()

    def _message(self, root, algorithm="sha256"):
        if algorithm == "sha384":
            return _encode(algorithm, self.version + 1, self.head, self.coverage, sha384(root).hexdigest())
        if algorithm != "sha256" or (self.last and self.last[0].algorithm != "sha256"):
            raise ValueError("unsupported archive algorithm or downgrade")
        return _encode(self.version + 1, self.head, sha256(root).hexdigest())

    def request(self, root, algorithm="sha256"):
        return request_stamp(self._message(root, algorithm), algorithm=algorithm)

    def append(self, root, seal):
        """Accept a fresh response before publishing its new head independently."""
        now = int(time.time())
        if type(seal.epoch) is not int or not 0 <= now - seal.epoch <= SKEW:
            raise ValueError("stale or future archive timestamp")
        result = self._advance(root, seal)
        if now != seal.epoch:
            seal.check(self._message(root, seal.algorithm), root, now)
        return result

    def _advance(self, root, seal):
        if type(seal.epoch) is not int or not self.epoch <= seal.epoch <= int(time.time()):
            raise ValueError("invalid archive chronology")
        if self.last:
            previous, message, issuer = self.last
            previous.check(message, issuer, seal.epoch)
        message = self._message(root, seal.algorithm)
        seal.check(message, root, seal.epoch)
        if self.source_keys & _keys(root, seal.token):
            raise ValueError("archive authority overlaps original timestamp authority")
        # Recompute over original bytes during replay, including legacy roots and status.
        values = (message, seal.query, seal.token, seal.crl, seal.request, seal.reply)
        covered = [sha384(value).hexdigest() for value in (root, *values)]
        coverage = sha384(_encode(self.coverage, seal.algorithm, seal.epoch, covered)).hexdigest()
        head = coverage
        if seal.algorithm == "sha256":
            hashes = [sha256(value).hexdigest() for value in values]
            head = sha256(_encode(seal.epoch, hashes)).hexdigest()
        return Archive(head, seal.epoch, self.source_keys, coverage, self.version + 1, (seal, message, root))


def review(data, approvals, *, trust, policy_head):
    """Use the same external policy head with which the caller verified trust."""
    approvals = tuple(approvals)
    history = inspect_history(data, approvals, **trust)
    if history.ocsp_sha256 == "unavailable" or not re.fullmatch("[a-f0-9]{64}", policy_head):
        raise ValueError("complete original status and policy head required")
    policy, _, token = json.loads(data)[:3]
    root = json.loads(_decode(policy))["root"].encode("ascii")
    reviews = sorted((name, epoch, sha256(sig).hexdigest()) for name, epoch, sig in approvals)
    message = _encode(history.identity, history.evidence_sha256, history.policy_sha256, policy_head, reviews)
    signatures = sorted((name, epoch, sha384(sig).hexdigest()) for name, epoch, sig in approvals)
    coverage = sha384(_encode(history.identity, sha384(data).hexdigest(), policy_head, signatures)).hexdigest()
    return Archive(sha256(message).hexdigest(), history.checked, _keys(root, _decode(token)), coverage)


def replay(archive, seals, *, roots, expected_head):
    """Roots and latest head come from the operator, never the stored seals."""
    if archive.version or not roots:
        raise ValueError("start at the reviewed archive with pinned roots")
    for root, seal in zip(roots, seals, strict=True):
        archive = archive._advance(root, seal)
    if not archive.version or archive.head != expected_head:
        raise ValueError("missing or stale archive head")
    return archive
