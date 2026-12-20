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


def exchange(path, action, identity, seq, previous, tip):
    """Odd events reserve the next receipt. Even events acknowledge local commit."""
    if (action not in ("prepare", "confirm", "check") or type(seq) is not int or seq < 1
            or not re.fullmatch("[a-f0-9]{96}", tip) or path.is_symlink() or not path.is_file()):
        raise ValueError("invalid transfer request")
    mode = "ro" if action == "check" else "rw"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN" if action == "check" else "BEGIN IMMEDIATE")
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
        prepared = [(start+1, tip)]
        confirmed = prepared + [(start+2, tip)]
        if action == "prepare" and not tail:
            db.execute("INSERT INTO events VALUES (?,?)", prepared[0])
        elif action == "confirm" and tail == prepared:
            db.execute("INSERT INTO events VALUES (?,?)", confirmed[1])
        elif tail != (prepared if action == "prepare" else confirmed):
            raise ValueError("unconfirmed or divergent receipt")
    return action, identity, seq, previous, tip
