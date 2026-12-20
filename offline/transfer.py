"""Offline receipt custodian. Only the custodian opens this file."""
from contextlib import closing
from dataclasses import dataclass
import re
import secrets
import sqlite3
from typing import Callable

from offline.witness import append_only


@dataclass(frozen=True)
class Transfer:
    identity: str
    exchange: Callable


def provision(path):
    identity = secrets.token_hex(32)
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE scope(id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)")
        db.execute("INSERT INTO scope VALUES (1,?)", (identity,))
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, tip TEXT NOT NULL)")
        append_only(db, "scope", "id")
        append_only(db, "events", "id")
    return identity


def exchange(path, action, identity, seq, previous, tip, nonce=None):
    """Odd events reserve the next receipt. Even events acknowledge local commit."""
    reads = ("check", "reserved", "nonce")
    if (action not in ("prepare", "confirm", *reads) or type(seq) is not int or seq < 1
            or (action == "nonce" and tip is not None)
            or (action != "nonce" and not re.fullmatch("[a-f0-9]{96}", tip or ""))
            or (nonce is not None and (action != "prepare" or not re.fullmatch("[a-f0-9]{64}", nonce)))
            or path.is_symlink() or not path.is_file()):
        raise ValueError("invalid transfer request")
    mode = "ro" if action in reads else "rw"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN" if action in reads else "BEGIN IMMEDIATE")
        if db.execute("SELECT identity FROM scope").fetchall() != [(identity,)]:
            raise ValueError("foreign receipt scope")
        events = db.execute("SELECT id,tip FROM events ORDER BY id").fetchall()
        for index, (number, value) in enumerate(events, 1):
            if number != index or (index % 2 == 0 and events[index-2][1] != value):
                raise ValueError("broken receipt history")
        start = 2 * (seq - 1)
        if start > len(events) or previous != (events[start-1][1] if start else None):
            raise ValueError("unexpected receipt predecessor")
        tail = events[start:]
        if action == "nonce":
            if len(tail) != 1:
                raise ValueError("pending enrollment required")
            return _nonce(db, seq)
        prepared = [(start+1, tip)]
        confirmed = prepared + [(start+2, tip)]
        if action == "prepare" and not tail:
            db.execute("INSERT INTO events VALUES (?,?)", prepared[0])
            if nonce is not None:
                # Older custodians have no nonce table. Never invent a missing nonce.
                if not _has_nonces(db):
                    db.execute("CREATE TABLE nonces(seq INTEGER PRIMARY KEY, value TEXT NOT NULL)")
                    append_only(db, "nonces", "seq")
                db.execute("INSERT INTO nonces VALUES (?,?)", (seq, nonce))
        elif action == "confirm" and tail == prepared:
            db.execute("INSERT INTO events VALUES (?,?)", confirmed[1])
        elif tail != (prepared if action in ("prepare", "reserved") else confirmed):
            raise ValueError("unconfirmed or divergent receipt")
        if nonce is not None and _nonce(db, seq) != nonce:
            raise ValueError("conflicting enrollment nonce")
    reply = (action, identity, seq, previous, tip)
    return reply if nonce is None else (*reply, nonce)


def _has_nonces(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='nonces'").fetchone()


def _nonce(db, seq):
    row = _has_nonces(db) and db.execute("SELECT value FROM nonces WHERE seq=?", (seq,)).fetchone()
    if not row or not re.fullmatch("[a-f0-9]{64}", row[0]):
        raise ValueError("missing enrollment nonce")
    return row[0]
