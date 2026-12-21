"""Independent offline state. Provision and administer outside the archive controller."""
from base64 import b64decode, b64encode
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3


def key_id(public):
    fields = public.split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        raise ValueError("expected an Ed25519 public key")
    raw = b64decode(fields[1], validate=True)
    if (len(raw) != 51 or raw[:19] != b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
            or b64encode(raw).decode() != fields[1]):
        raise ValueError("invalid Ed25519 key")
    return sha256(raw).hexdigest()


def append_only(db, table, key):
    """Static schema names only."""
    for event in ("INSERT", "UPDATE", "DELETE"):
        guard = ""
        if event == "INSERT":
            match = f"{key}=NEW.{key}"
            if table == "keys":
                match += " OR since=NEW.since"
            guard = f"WHEN EXISTS(SELECT 1 FROM {table} WHERE {match})"
        db.execute(f"""CREATE TRIGGER {table}_{event} BEFORE {event} ON {table}
                       {guard} BEGIN SELECT RAISE(ABORT, 'immutable witness'); END""")


@dataclass(frozen=True)
class Witness:
    path: Path
    identity: str

    @classmethod
    def provision(cls, path, public, since):
        first = key_id(public)
        if type(since) is not int or since <= 0:
            raise ValueError("invalid activation")
        path.touch(exist_ok=False)
        identity = secrets.token_hex(32)
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                BEGIN;
                CREATE TABLE identity(id TEXT PRIMARY KEY) WITHOUT ROWID;
                CREATE TABLE keys(id TEXT PRIMARY KEY, since INTEGER UNIQUE NOT NULL) WITHOUT ROWID;
                CREATE TABLE revoked(id TEXT PRIMARY KEY REFERENCES keys(id)) WITHOUT ROWID;
                CREATE TABLE records(slot TEXT PRIMARY KEY, digest TEXT NOT NULL,
                                     issuer TEXT NOT NULL REFERENCES keys(id)) WITHOUT ROWID;
                CREATE TABLE spent(slot TEXT PRIMARY KEY REFERENCES records(slot),
                                   receiver INTEGER NOT NULL, claimed INTEGER NOT NULL) WITHOUT ROWID;
            """)
            for table, key in (("identity", "id"), ("keys", "id"), ("revoked", "id"),
                               ("records", "slot"), ("spent", "slot")):
                append_only(db, table, key)
            db.execute("INSERT INTO identity VALUES (?)", (identity,))
            db.execute("INSERT INTO keys VALUES (?,?)", (first, since))
        return cls(path, identity)

    @contextmanager
    def transaction(self, write):
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("missing witness")
        uri = self.path.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if db.execute("SELECT id FROM identity").fetchall() != [(self.identity,)]:
                raise ValueError("wrong witness")
            yield db

    def rotate(self, current, replacement, since):
        with self.transaction(True) as db:
            active, start = db.execute("SELECT id,since FROM keys ORDER BY since DESC LIMIT 1").fetchone()
            if active != key_id(current) or type(since) is not int or since <= start:
                raise ValueError("stale rotation")
            db.execute("INSERT INTO keys VALUES (?,?)", (key_id(replacement), since))

    def revoke(self, public):
        with self.transaction(True) as db:
            db.execute("INSERT INTO revoked VALUES (?)", (key_id(public),))

    @contextmanager
    def observe(self, ticket, public, *, register=False, claim=None, local=None, signature=None):
        issuer = key_id(public)
        digest = sha256(ticket.message()).hexdigest()
        with self.transaction(register or claim is not None) as db:
            if db.execute("SELECT 1 FROM revoked WHERE id=?", (issuer,)).fetchone():
                raise ValueError("revoked issuer")
            if register:
                active, start = db.execute("SELECT id,since FROM keys ORDER BY since DESC LIMIT 1").fetchone()
                if active != issuer or ticket.issued < start:
                    raise ValueError("inactive issuer")
                db.execute("INSERT INTO records VALUES (?,?,?)", (ticket.slot, digest, issuer))
            else:
                record = db.execute("SELECT digest,issuer FROM records WHERE slot=?", (ticket.slot,)).fetchone()
                spent = db.execute("SELECT receiver,claimed FROM spent WHERE slot=?", (ticket.slot,)).fetchone()
                if record != (digest, issuer) or spent != local:
                    raise ValueError("archive diverges from witness")
                if claim is not None:
                    db.execute("INSERT INTO spent VALUES (?,?,?)", (ticket.slot, *claim))
            yield
