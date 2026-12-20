"""Offline operator intent deposits. Each keeper owns its key and SQLite file."""
from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3
from typing import Callable

from offline import channel_registry as registry
from offline.guard import verify_armor
from offline.witness import append_only, key_id
from tools.signed_evidence import sign_message

DOMAIN = "flowaxis-operator-intent-custody-v1"


def _statement(identity, rows):
    previous = registry._receipt(identity, rows[:-1])
    intent = registry._intent(identity, previous, rows[-1])
    fields = (identity, previous, rows[-1], intent, registry._receipt(identity, rows))
    return json.dumps(fields, separators=(",", ":")).encode()


def _extend(identity, rows, data):
    owner, _, row, _, _ = json.loads(data)
    if owner != identity or len(row) != 4 or type(row[0]) is not int or row[0] != len(rows)+1:
        raise ValueError("wrong intent identity or sequence")
    rows.append(tuple(row))
    if len(rows) == 1:
        registry.channel._hex(identity, 64)
        registry.channel._hex(row[2], 96)
        registry.channel._hex(row[3], 96)
    else:
        registry._validate_successor(rows)
    if data != _statement(identity, rows):
        raise ValueError("invalid intent chain")


def provision(path, identity, enrollment):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE scope(id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, policy TEXT)")
        db.execute("INSERT INTO scope VALUES(1,?,?)", (identity, enrollment))
        db.execute("CREATE TABLE deposits(seq INTEGER PRIMARY KEY, data BLOB NOT NULL, signature BLOB NOT NULL)")
        append_only(db, "scope", "id")
        append_only(db, "deposits", "seq")


def _connect(path, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing keeper journal")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)


def read(path):
    with closing(_connect(path, "ro")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return db.execute("SELECT data,signature FROM deposits ORDER BY seq").fetchall()


def deposit(path, private_key, data):
    """Return only after commit. An exact retry may recover a lost acknowledgement."""
    with closing(_connect(path, "rw")) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        identity, policy = db.execute("SELECT owner,policy FROM scope WHERE id=1").fetchone()
        rows = []
        for seq, stored, signature in db.execute("SELECT * FROM deposits ORDER BY seq"):
            if seq != len(rows)+1:
                raise ValueError("broken keeper sequence")
            _extend(identity, rows, stored)
        if rows and rows[0][1] != policy:
            raise ValueError("wrong keeper policy")
        if rows and data == stored:
            return signature
        _extend(identity, rows, data)
        if rows[0][1] != policy:
            raise ValueError("wrong keeper policy")
        signature = sign_message(data, private_key, DOMAIN)
        db.execute("INSERT INTO deposits VALUES (?,?,?)", (len(rows), data, signature))
    return signature


@dataclass(frozen=True)
class Escrow:
    keys: tuple
    submit: Callable

    @property
    def enrollment(self):
        ids = tuple(map(key_id, self.keys))
        if len(ids) != 2 or len(set(ids)) != 2:
            raise ValueError("two distinct intent keepers required")
        return "escrow-v1/" + "/".join(ids)

    def verify(self, identity, rows, proofs):
        if rows[0][1] != self.enrollment:
            raise ValueError("wrong intent keepers")
        expected = _statement(identity, rows)
        for key, (data, signature) in zip(self.keys, proofs, strict=True):
            if data != expected:
                raise ValueError("wrong retained intent")
            verify_armor(data, signature, key, DOMAIN)

    def retain(self, identity, rows):
        data = _statement(identity, rows)
        self.verify(identity, rows, ((data, self.submit(i, data)) for i in range(2)))

    def reconstruct(self, identity, receipt, journals):
        if len(journals) != 2:
            raise ValueError("both keeper histories required")
        rows = []
        for pair in zip(*journals, strict=True):
            _extend(identity, rows, pair[0][0])
            self.verify(identity, rows, pair)
        if not rows or registry._receipt(identity, rows) != receipt:
            raise ValueError("keeper histories do not match committed receipt")
        return rows
