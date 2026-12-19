"""Local append-only archive for independently countersigned offline observations."""
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import sqlite3

from offline.witness import append_only
from tools.signed_evidence import verify_message

DOMAIN = "flowaxis-offline-retention-v1"
WEEK = 7 * 86400


@dataclass(frozen=True)
class Ticket:
    repository: int
    run: int
    attempt: int
    head: str
    executor: str
    workflow: str
    profile: str
    digest: str
    issued: int
    retain_until: int

    def message(self):
        if (any(type(n) is not int or n <= 0 for n in
                (self.repository, self.run, self.attempt, self.issued, self.retain_until))
                or self.retain_until != self.issued + WEEK
                or self.profile not in ("aws-python", "aws-lambda", "aws-ecs")
                or not re.fullmatch("[0-9a-f]{64}", self.digest)
                or not all(re.fullmatch("[0-9a-f]{40}", value)
                           for value in (self.head, self.executor, self.workflow))):
            raise ValueError("invalid retention policy")
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()

    @property
    def slot(self):
        # Attempts cannot replace the original observation.
        return f"{self.repository}/{self.run}/{self.profile}"


def initialize(path):
    path.touch(exist_ok=False)
    with closing(connect(path, "rw")) as db:
        db.executescript("""
            BEGIN;
            CREATE TABLE observations(slot TEXT PRIMARY KEY NOT NULL, message BLOB NOT NULL,
                                 signature BLOB NOT NULL, payload BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE claims(slot TEXT PRIMARY KEY NOT NULL REFERENCES observations(slot),
                                receiver INTEGER NOT NULL, claimed INTEGER NOT NULL) WITHOUT ROWID;
        """)
        for table in ("observations", "claims"):
            append_only(db, table, "slot")
        db.commit()


def connect(path, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or linked archive")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def validate(ticket, payload, signature, authority, now):
    message = ticket.message()
    if (type(now) is not int or not ticket.issued <= now < ticket.retain_until
            or not 0 < len(payload) <= 128 * 1024 * 1024
            or sha256(payload).hexdigest() != ticket.digest):
        raise ValueError("outside retention window or wrong bytes")
    verify_message(message, signature, authority, DOMAIN)
    return message


def retain(path, ticket, payload, signature, *, authority, now, witness):
    message = validate(ticket, payload, signature, authority, now)
    with closing(connect(path, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        with witness.observe(ticket, authority, register=True, signature=signature):
            db.execute("INSERT INTO observations VALUES (?,?,?,?)", (ticket.slot, message, signature, payload))


def _verified_row(db, expected, authority, now, *, legacy=False):
    table = "archive" if legacy else "observations"
    row = db.execute(f"SELECT message,signature,payload FROM {table} WHERE slot=?",
                     (expected.slot,)).fetchone()
    if not row or row[0] != expected.message():
        raise ValueError("missing or substituted observation")
    validate(expected, row[2], row[1], authority, now)
    local = db.execute("SELECT receiver,claimed FROM claims WHERE slot=?", (expected.slot,)).fetchone()
    return row[2], local, row[1]


def inspect_legacy(path, expected, *, authority, now):
    """Metadata only for independently pinned, closed pre-witness archives."""
    with closing(connect(path, "ro")) as db:
        db.execute("BEGIN")
        return _verified_row(db, expected, authority, now, legacy=True)[1]


def recover(path, expected, *, authority, now, witness, receiver=None):
    """Commit the independent reservation first. Never release bytes on partial commit."""
    claim = None
    if receiver is not None:
        if (type(receiver) is not int or receiver <= 0 or receiver == expected.run
                or type(now) is not int or now >= expected.issued + 86400):
            raise ValueError("invalid receiver or expired claim")
        claim = (receiver, now)
    with closing(connect(path, "ro" if claim is None else "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE" if claim else "BEGIN")
        payload, local, signature = _verified_row(db, expected, authority, now)
        with witness.observe(expected, authority, claim=claim, local=local, signature=signature):
            if claim is None:
                return local
            db.execute("INSERT INTO claims VALUES (?,?,?)", (expected.slot, *claim))
    return payload
