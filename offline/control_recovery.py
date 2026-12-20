"""Independent supervisor checkpoint and automatic restoration of absent controls."""
from contextlib import closing
from hashlib import sha384
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from offline.custody_channel import _hex
from offline.export_trust import _initialize, _root
from offline.witness import append_only


def routes_table(db, schema="main"):
    db.execute(f"CREATE TABLE {schema}.routes(id INTEGER PRIMARY KEY, east TEXT, west TEXT)")
    for event in ("UPDATE", "DELETE"):
        db.execute(f"CREATE TRIGGER {schema}.no_{event} BEFORE {event} ON routes "
                   "BEGIN SELECT RAISE(ABORT,'immutable route'); END")


def _history(db, schema):
    return tuple(db.execute(f"SELECT * FROM {schema}.{table} ORDER BY seq").fetchall()
                 for table in ("pins", "pending"))


def _digest(root, history, routes):
    return sha384(json.dumps([root, history, routes], separators=(",", ":")).encode()).hexdigest()


def create(path, root, db, *, saved=None):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as seal, seal:
        seal.execute("BEGIN IMMEDIATE")
        seal.execute("CREATE TABLE checkpoints(id INTEGER PRIMARY KEY, root TEXT, digest TEXT)")
        append_only(seal, "checkpoints", "id")
        routes_table(seal)
        if saved is None:
            seal.execute("INSERT INTO checkpoints VALUES(1,?,?)", (root, _digest(root, _history(db, "main"), [])))
        else:
            checkpoints, routes = saved
            seal.executemany("INSERT INTO checkpoints VALUES(?,?,?)", checkpoints)
            seal.executemany("INSERT INTO routes VALUES(?,?,?)", routes)


def _open(path, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing supervisor root")
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def read_root(path):
    with closing(_open(path, "ro")) as db:
        return _hex(db.execute("SELECT root FROM checkpoints WHERE id=1").fetchone()[0], 96)


def _tip(db, schema, root):
    row = db.execute(f"SELECT root,digest FROM {schema}.checkpoints ORDER BY id DESC LIMIT 1").fetchone()
    if not row or row[0] != root:
        raise ValueError("foreign supervisor checkpoint")
    return row[1], db.execute(f"SELECT * FROM {schema}.routes ORDER BY id").fetchall()


def checkpoint(db, path, root, *, advance=False):
    """Compare on entry and advance in the same attached transaction as all four stores."""
    if not advance:
        if path.is_symlink() or not path.is_file():
            raise ValueError("missing supervisor root")
        db.execute("ATTACH DATABASE ? AS seal", (path.as_uri() + "?mode=rw",))
        if (db.execute("PRAGMA seal.journal_mode").fetchone() != ("delete",)
                or db.execute("PRAGMA seal.synchronous").fetchone()[0] < 2):
            raise ValueError("unsafe checkpoint storage")
    previous, saved = _tip(db, "seal", root)
    routes = db.execute("SELECT * FROM main.routes ORDER BY id").fetchall()
    if routes != db.execute("SELECT * FROM peer.routes ORDER BY id").fetchall():
        raise ValueError("reference routes diverged")
    digest = _digest(root, _history(db, "main"), routes)
    if not advance:
        if digest != previous or routes != saved:
            raise ValueError("protected floor differs from checkpoint")
    elif digest != previous:
        if routes[:len(saved)] != saved:
            raise ValueError("changed historical route")
        db.executemany("INSERT INTO seal.routes VALUES(?,?,?)", routes[len(saved):])
        db.execute("INSERT INTO seal.checkpoints(root,digest) VALUES(?,?)", (root, digest))


def _publish(path, slot, policy, salt, history, routes):
    # An interrupted build never exposes an empty or partially populated control.
    with TemporaryDirectory(dir=path.parent) as tmp:
        fresh = Path(tmp) / "control.db"
        _initialize(fresh, slot, policy, salt, *history)
        with closing(sqlite3.connect(fresh)) as db, db:
            routes_table(db)
            db.executemany("INSERT INTO routes VALUES(?,?,?)", routes)
        os.link(fresh, path)


def restore_missing(base, controls, root, seal):
    if all(p.is_file() for p in controls):
        return
    with closing(_open(seal, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        digest, routes = _tip(db, "main", root)
        missing = []
        sources = []
        for slot, path in enumerate(controls):
            if path.parent.is_symlink() or path.is_symlink() or not path.parent.is_dir():
                raise ValueError("unsafe control location")
            if path.exists():
                sources.append((slot, path, True))
            else:
                if any(path.with_name(path.name + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
                    raise ValueError("unresolved control journal")
                missing.append((slot, path))
        if not missing:
            return
        if routes:
            for slot, name in enumerate(routes[-1][1:]):
                directory = base / ("east", "west")[slot]
                path = directory / _hex(name, 32)
                if directory.is_symlink() or path.is_symlink() or not directory.is_dir():
                    raise ValueError("unsafe reference location")
                if path.exists():
                    sources.append((slot, path, False))
        if not sources:
            raise ValueError("missing live recovery evidence")
        for slot, path, control in sources:
            with closing(_open(path, "ro")) as source:
                source.execute("BEGIN")
                scope = source.execute("SELECT * FROM scope").fetchall()
                if len(scope) != 1 or scope[0][:2] != (1, slot):
                    raise ValueError("wrong recovery slot")
                policy, salt = scope[0][2:]
                history = _history(source, "main")
                if (not salt.startswith("managed-v2/") or _root(policy, salt) != root
                        or _digest(root, history, routes) != digest
                        or (control and routes != source.execute("SELECT * FROM routes ORDER BY id").fetchall())):
                    raise ValueError("missing live control with inconsistent recovery evidence")
        for slot, path in missing:
            _publish(path, slot, policy, salt, history, routes)
