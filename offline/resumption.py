"""Local CI recovery drill only. No credentials or live issuance interfaces."""
from contextlib import closing
from dataclasses import asdict
import json
import re
import secrets
import sqlite3

from offline.archive import _decode
from offline.guard import verify_armor
from offline.reconciliation import SEATS, reconcile
from offline.references import receipt
from offline.witness import append_only, key_id

ENROLL = "flowaxis-ci-drill-enroll-v1"
ACCEPT = "flowaxis-ci-drill-accept-v1"
RESUME = "flowaxis-ci-drill-resume-v1"
PROBE = "flowaxis-ci-drill-probe-v1"
ROSTER = (*SEATS, "keeper-1", "keeper-2")


def _encode(*fields):
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("ascii")


def proposal(incident, target, roster, approvers):
    """Recheck the complete incident, never a caller-supplied summary."""
    frozen = reconcile(**incident)
    if not re.fullmatch("[0-9a-f]{64}", target) or target == frozen.identity:
        raise ValueError("fresh simulation identity required")
    custody = incident["custody"]
    trust = incident["trust"]
    policy = json.loads(_decode(json.loads(incident["data"])[0]))
    previous = [incident["operator"], custody.witness, *custody.guardians, *incident["keepers"],
                *trust["reviewers"].values(), *policy["custodians"].values()]
    previous.extend(change.successor for change, _ in custody.checkpoints if change is not None)
    excluded = trust["revoked"] | {key_id(k) for k in previous}
    roles = dict(zip(ROSTER, map(key_id, roster), strict=True))
    reviewers = [key_id(key) for key in approvers]
    keys = set(roles.values()) | set(reviewers)
    if len(reviewers) != 2 or len(keys) != len(ROSTER) + 2 or keys & excluded:
        raise ValueError("fresh independent drill keys required")
    return _encode(ENROLL, asdict(frozen), target, roles, reviewers)


def provision(path, approvers):
    """Create once in the supervisor's private workspace."""
    pins = tuple(key_id(k) for k in approvers)
    if len(pins) != 2 or len(set(pins)) != 2:
        raise ValueError("two decision keys required")
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE authority(id INTEGER PRIMARY KEY CHECK(id=1), pins BLOB NOT NULL)")
        db.execute("INSERT INTO authority VALUES (1,?)", (_encode(*pins),))
        append_only(db, "authority", "id")
        db.execute("CREATE TABLE enrollments(source TEXT PRIMARY KEY, target TEXT UNIQUE, "
                   "digest TEXT UNIQUE, challenge BLOB NOT NULL)")
        db.execute("CREATE TABLE probes(digest TEXT PRIMARY KEY, result BLOB NOT NULL)")
        append_only(db, "enrollments", "source")
        append_only(db, "probes", "digest")


def _open(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing drill ledger")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)


def _authorize(db, approvers):
    pins = _encode(*(key_id(k) for k in approvers))
    if db.execute("SELECT pins FROM authority WHERE id=1").fetchone() != (pins,):
        raise ValueError("unexpected decision keys")


def _verify(message, keys, signatures, domain):
    for key, signature in zip(keys, signatures, strict=True):
        verify_armor(message, signature, key, domain)


def enroll(path, incident, target, roster, approvers, approvals, acceptances):
    roster, approvers = tuple(roster), tuple(approvers)
    message = proposal(incident, target, roster, approvers)
    _verify(message, approvers, approvals, ENROLL)
    _verify(message, roster, acceptances, ACCEPT)
    source = incident["trust"]["identity"]
    digest = receipt(message)
    challenge = _encode(RESUME, digest, secrets.token_hex(32), "synthetic-check-only")
    with closing(_open(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _authorize(db, approvers)
        if db.execute("SELECT 1 FROM enrollments WHERE source IN (?,?) OR target IN (?,?)",
                      (source, target, source, target)).fetchone():
            raise ValueError("drill identity already used")
        db.execute("INSERT INTO enrollments VALUES (?,?,?,?)", (source, target, digest, challenge))
    return challenge


def _result(challenge, digest, target, roster, approvers, releases, proofs):
    fields = json.loads(challenge)
    if (not isinstance(fields, list) or len(fields) != 4 or fields[:2] != [RESUME, digest]
            or not re.fullmatch("[0-9a-f]{64}", fields[2]) or fields[3] != "synthetic-check-only"):
        raise ValueError("unexpected drill challenge")
    _verify(challenge, approvers, releases, RESUME)
    _verify(challenge, roster[:2], proofs, PROBE)
    return _encode(PROBE, target, digest, receipt(challenge), "simulated", "source-frozen")


def simulate(path, incident, target, roster, approvers, releases, proofs):
    """Consume the persisted challenge once after independent release and a two-role probe."""
    roster, approvers = tuple(roster), tuple(approvers)
    digest = receipt(proposal(incident, target, roster, approvers))
    with closing(_open(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _authorize(db, approvers)
        row = db.execute("SELECT challenge FROM enrollments WHERE digest=?", (digest,)).fetchone()
        if not row or db.execute("SELECT 1 FROM probes WHERE digest=?", (digest,)).fetchone():
            raise ValueError("missing or consumed drill enrollment")
        challenge = row[0]
        result = _result(challenge, digest, target, roster, approvers, releases, proofs)
        db.execute("INSERT INTO probes VALUES (?,?)", (digest, result))
    return result


def inspect(path, incident, target, roster, approvers, approvals, acceptances, releases, proofs,
            *, expected_result):
    """Read a completed drill without replaying the transition or consuming a challenge."""
    roster, approvers = tuple(roster), tuple(approvers)
    message = proposal(incident, target, roster, approvers)
    _verify(message, approvers, approvals, ENROLL)
    _verify(message, roster, acceptances, ACCEPT)
    digest = receipt(message)
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing drill ledger")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        _authorize(db, approvers)
        row = db.execute("SELECT challenge,result FROM enrollments JOIN probes USING(digest) "
                         "WHERE digest=? AND source=? AND target=?",
                         (digest, incident["trust"]["identity"], target)).fetchone()
    if not row or receipt(row[1]) != expected_result:
        raise ValueError("missing or stale drill receipt")
    if row[1] != _result(row[0], digest, target, roster, approvers, releases, proofs):
        raise ValueError("inconsistent drill receipt")
    return row[1]
