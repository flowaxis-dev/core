"""Offline receipt custodian. Only the custodian opens this file."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha384
import json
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
    _create(path, identity, [], [])
    return identity


def _create(path, identity, events, nonces):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE scope(id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)")
        db.execute("INSERT INTO scope VALUES (1,?)", (identity,))
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, tip TEXT NOT NULL)")
        append_only(db, "scope", "id")
        append_only(db, "events", "id")
        db.executemany("INSERT INTO events VALUES (?,?)", events)
        _create_nonces(db)
        db.executemany("INSERT INTO nonces VALUES (?,?)", nonces)


def _create_nonces(db):
    db.execute("CREATE TABLE nonces(seq INTEGER PRIMARY KEY, value TEXT NOT NULL)")
    append_only(db, "nonces", "seq")


def _encode(identity, events, nonces):
    if not re.fullmatch("[a-f0-9]{64}", identity):
        raise ValueError("invalid custody identity")
    for index, (number, value) in enumerate(events, 1):
        if (type(number) is not int or number != index or not re.fullmatch("[a-f0-9]{96}", value)
                or (index % 2 == 0 and events[index-2][1] != value)):
            raise ValueError("broken receipt history")
    last = 0
    for seq, value in nonces:
        if (type(seq) is not int or not last < seq <= (len(events)+1)//2
                or not re.fullmatch("[a-f0-9]{64}", value)):
            raise ValueError("broken nonce history")
        last = seq
    return json.dumps(["flowaxis-custodian-v1", identity, events, nonces], separators=(",", ":")).encode()


def _snapshot(db, identity):
    if db.execute("SELECT identity FROM scope").fetchall() != [(identity,)]:
        raise ValueError("foreign receipt scope")
    events = db.execute("SELECT id,tip FROM events ORDER BY id").fetchall()
    nonces = db.execute("SELECT seq,value FROM nonces ORDER BY seq").fetchall() if _has_nonces(db) else []
    return events, _encode(identity, events, nonces)


def snapshot(path, identity):
    """Private recovery material. Retain its SHA-384 separately."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing custodian")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        return _snapshot(db, identity)[1]


def restore(path, identity, data, *, expected):
    """Only an independently pinned, canonical snapshot can populate a fresh file."""
    if sha384(data).hexdigest() != expected:
        raise ValueError("stale or changed custody backup")
    _, owner, events, nonces = json.loads(data)
    if owner != identity or data != _encode(identity, events, nonces):
        raise ValueError("foreign or noncanonical custody backup")
    _create(path, identity, events, nonces)
    if snapshot(path, identity) != data:
        raise ValueError("custody readback failed")


def exchange(path, action, identity, seq, previous, tip, nonce=None, *, expected=None):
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
        events, data = _snapshot(db, identity)
        if expected is not None and sha384(data).hexdigest() != expected:
            # A lost acknowledgement may leave the caller exactly one append behind.
            # Only re-acknowledge that same write. Never extend a stale checkpoint.
            _, _, _, nonces = json.loads(data)
            pending = action == "prepare"
            index = 2*seq - int(pending)
            if (action not in ("prepare", "confirm") or len(events) != index
                    or events[-1][1] != tip):
                raise ValueError("stale custodian checkpoint")
            if pending:
                saved = nonces.pop()[1] if nonces and nonces[-1][0] == seq else None
                if saved != nonce:
                    raise ValueError("conflicting enrollment nonce")
            before = _encode(identity, events[:-1], nonces)
            if sha384(before).hexdigest() != expected:
                raise ValueError("stale custodian checkpoint")
        start = 2 * (seq - 1)
        if start > len(events) or previous != (events[start-1][1] if start else None):
            raise ValueError("unexpected receipt predecessor")
        tail = events[start:]
        if action == "nonce":
            if len(tail) != 1:
                raise ValueError("pending enrollment required")
            value = _nonce(db, seq)
            return value if expected is None else (value, expected)
        prepared = [(start+1, tip)]
        confirmed = prepared + [(start+2, tip)]
        if action == "prepare" and not tail:
            db.execute("INSERT INTO events VALUES (?,?)", prepared[0])
            if nonce is not None:
                # Older custodians have no nonce table. Never invent a missing nonce.
                if not _has_nonces(db):
                    _create_nonces(db)
                db.execute("INSERT INTO nonces VALUES (?,?)", (seq, nonce))
        elif action == "confirm" and tail == prepared:
            db.execute("INSERT INTO events VALUES (?,?)", confirmed[1])
        elif tail != (prepared if action in ("prepare", "reserved") else confirmed):
            raise ValueError("unconfirmed or divergent receipt")
        if nonce is not None and _nonce(db, seq) != nonce:
            raise ValueError("conflicting enrollment nonce")
        if expected is not None:
            current = sha384(_snapshot(db, identity)[1]).hexdigest()
    reply = (action, identity, seq, previous, tip)
    if nonce is not None:
        reply += (nonce,)
    return reply if expected is None else (reply, current)


def _has_nonces(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='nonces'").fetchone()


def _nonce(db, seq):
    row = _has_nonces(db) and db.execute("SELECT value FROM nonces WHERE seq=?", (seq,)).fetchone()
    if not row or not re.fullmatch("[a-f0-9]{64}", row[0]):
        raise ValueError("missing enrollment nonce")
    return row[0]
