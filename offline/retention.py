"""Local append-only archive for independently countersigned offline observations."""
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import sqlite3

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
            CREATE TABLE archive(slot TEXT PRIMARY KEY NOT NULL, message BLOB NOT NULL,
                                 signature BLOB NOT NULL, payload BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE claims(slot TEXT PRIMARY KEY NOT NULL REFERENCES archive(slot),
                                receiver INTEGER NOT NULL, claimed INTEGER NOT NULL) WITHOUT ROWID;
        """)
        for table in ("archive", "claims"):
            for event in ("UPDATE", "DELETE", "INSERT"):
                guard = (f"WHEN EXISTS(SELECT 1 FROM {table} WHERE slot=NEW.slot)"
                         if event == "INSERT" else "")
                db.execute(f"""CREATE TRIGGER {table}_{event} BEFORE {event} ON {table}
                               {guard} BEGIN SELECT RAISE(ABORT, 'immutable slot'); END""")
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


def retain(path, ticket, payload, signature, *, authority, now):
    message = validate(ticket, payload, signature, authority, now)
    with closing(connect(path, "rw")) as db, db:
        db.execute("INSERT INTO archive VALUES (?,?,?,?)", (ticket.slot, message, signature, payload))


def recover(path, expected, *, authority, now, receiver=None):
    """Without a receiver, return only audit metadata. Commit before releasing bytes."""
    with closing(connect(path, "ro" if receiver is None else "rw")) as db, db:
        if receiver is not None:
            if (type(receiver) is not int or receiver <= 0 or receiver == expected.run
                    or type(now) is not int or now >= expected.issued + 86400):
                raise ValueError("invalid receiver or expired claim")
            db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT message,signature,payload FROM archive WHERE slot=?",
                         (expected.slot,)).fetchone()
        if not row or row[0] != expected.message():
            raise ValueError("missing or substituted observation")
        validate(expected, row[2], row[1], authority, now)
        if receiver is None:
            return db.execute("SELECT receiver,claimed FROM claims WHERE slot=?", (expected.slot,)).fetchone()
        db.execute("INSERT INTO claims VALUES (?,?,?)", (expected.slot, receiver, now))
    return row[2]
