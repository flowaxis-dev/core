"""Independent local authority for a replaceable offline supervisor."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory


def domain(base):
    return base.with_name("." + base.name + ".custody")


def _require(path):
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("missing independent supervisor storage")
    return path.as_uri() + "?mode=rw"


def _identity(path):
    stat = path.stat()
    if not stat.st_ino or (not path.is_dir() and stat.st_nlink != 1):
        raise ValueError("ambiguous storage identity")
    return f"{stat.st_dev}/{stat.st_ino}"


def _binding(base):
    external = domain(base)
    return json.dumps([str(base), _identity(base), _identity(external/"gate"),
                       _identity(external/"authority")])


def initialize(base, snapshot):
    external = domain(base)
    with closing(sqlite3.connect(external/"authority")) as db, db:
        db.execute("CREATE TABLE state(id INTEGER PRIMARY KEY, token TEXT, snapshot TEXT, file_id TEXT)")
        db.execute("INSERT INTO state VALUES(1,NULL,?,NULL)", (snapshot,))
    with closing(sqlite3.connect(external/"gate")) as db, db:
        db.execute("CREATE TABLE gate(binding TEXT NOT NULL)")
        db.execute("INSERT INTO gate VALUES(?)", (_binding(base),))


@contextmanager
def gate(base, exclusive):
    external = domain(base)
    _require(external/"authority")
    with closing(sqlite3.connect(_require(external/"gate"), uri=True, timeout=30)) as db, db:
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("unsafe gate")
        db.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN")
        if db.execute("SELECT binding FROM gate").fetchall() != [(_binding(base),)]:
            raise ValueError("isolated supervisor copy")
        yield


def _attach(db, path, schema):
    db.execute(f"ATTACH DATABASE ? AS {schema}", (_require(path),))
    if (db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",)
            or db.execute(f"PRAGMA {schema}.synchronous").fetchone()[0] < 2):
        raise ValueError("unsafe supervisor storage")


def _match(db, base, schema):
    path = base/"supervisor"/"state"
    _attach(db, path, "guard")
    row = db.execute(f"SELECT token,snapshot,file_id FROM {schema}.state WHERE id=1").fetchone()
    if not row or row[2] != _identity(path):
        raise ValueError("isolated supervisor copy")
    if db.execute("SELECT token,snapshot FROM guard.state WHERE id=1").fetchone() != row[:2]:
        raise ValueError("stale supervisor state")
    return row[:2]


def checkpoint(db, base, snapshot, advance):
    if not advance:
        _attach(db, domain(base)/"authority", "authority")
        if _match(db, base, "authority")[1] != snapshot:
            raise ValueError("retained checkpoint mismatch")
    else:
        for schema in ("guard", "authority"):
            db.execute(f"UPDATE {schema}.state SET snapshot=?1 WHERE id=1 AND snapshot<>?1", (snapshot,))


def _open(base):
    return sqlite3.connect(_require(domain(base)/"authority"), uri=True, timeout=30)


def check_session(base, token):
    with closing(_open(base)) as db, db:
        db.execute("BEGIN")
        if _match(db, base, "main")[0] != token:
            raise ValueError("stale writer session")


def takeover(base):
    """Called under the exclusive external gate. Never adopt a surviving copy."""
    directory = base/"supervisor"
    path = directory/"state"
    if directory.is_symlink() or path.is_symlink():
        raise ValueError("unsafe supervisor location")
    token = secrets.token_hex(32)
    with closing(_open(base)) as db:
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("unsafe authority storage")
        db.execute("PRAGMA synchronous=FULL")
        if path.exists():
            with db:
                db.execute("BEGIN IMMEDIATE")
                _, snapshot = _match(db, base, "main")
                for schema in ("main", "guard"):
                    db.execute(f"UPDATE {schema}.state SET token=? WHERE id=1", (token,))
        else:
            if any((directory/("state"+suffix)).exists() for suffix in ("-journal", "-wal", "-shm")):
                raise ValueError("unresolved supervisor journal")
            directory.mkdir(exist_ok=True)
            snapshot, = db.execute("SELECT snapshot FROM state WHERE id=1").fetchone()
            with TemporaryDirectory(dir=directory) as tmp:
                fresh = Path(tmp)/"state"
                with closing(sqlite3.connect(fresh)) as new, new:
                    new.execute("CREATE TABLE state(id INTEGER PRIMARY KEY, token TEXT, snapshot TEXT)")
                    new.execute("INSERT INTO state VALUES(1,?,?)", (token, snapshot))
                # Invalidate the former session before publication. An interrupted
                # installation with no destination can safely issue another token.
                with db:
                    db.execute("UPDATE state SET token=?,file_id=? WHERE id=1", (token, _identity(fresh)))
                os.link(fresh, path)
    return token, snapshot
