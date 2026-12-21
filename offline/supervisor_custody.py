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


def stores(base):
    return domain(base)/"authority", base.with_name("." + base.name + ".standby")


def _binding(home, base):
    return json.dumps([str(home), secrets.token_hex(32), str(base),
                       _identity(base), *map(_identity, stores(base))])


def seed(base, snapshot):
    for path in stores(base):
        path.touch(exist_ok=False)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA user_version=2")
            db.execute("CREATE TABLE state(id INTEGER PRIMARY KEY, token TEXT, snapshot TEXT, file_id TEXT)")
            db.execute("INSERT INTO state VALUES(1,NULL,?,NULL)", (snapshot,))


def initialize(base, snapshot):
    seed(base, snapshot)
    binding = _binding(base, base)
    for path in gates(base):
        _publish_gate(path, binding)


def activate(db, home, active, target):
    # Retire every available source in the same rollback-journal transaction
    # as the route. Replaying just the old route cannot revive a retired writer.
    for index, path in enumerate(stores(active)):
        if path.exists():
            schema = f"old{index}"
            _attach(db, path, schema)
            db.execute(f"UPDATE {schema}.state SET token='retired' WHERE id=1")
    _update_route(db, _binding(home, target))


def gates(home):
    return (domain(home)/"gate", home.with_name("." + home.name + ".gate-east"),
            home.with_name("." + home.name + ".gate-west"))


def _publish_gate(path, binding):
    # Only the exclusive holders of the surviving gates can publish a peer.
    path.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        fresh = Path(tmp)/"gate"
        with closing(sqlite3.connect(fresh)) as db, db:
            db.execute("CREATE TABLE gate(binding TEXT NOT NULL)")
            db.execute("INSERT INTO gate VALUES(?)", (binding,))
            db.execute("CREATE TABLE slot(path TEXT, identity TEXT)")
            db.execute("INSERT INTO slot VALUES(?,?)", (str(path), _identity(fresh)))
        if path.exists() or path.is_symlink():
            raise ValueError("conflicting gate")
        fresh.rename(path)


def _update_route(db, binding):
    for schema in ("main", "peer1", "peer2"):
        db.execute(f"UPDATE {schema}.gate SET binding=?", (binding,))


def _available(home):
    present = []
    for path in gates(home):
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("unsafe gate location")
        if path.exists():
            present.append(path)
        elif any(path.with_name(path.name+s).exists() for s in ("-journal", "-wal", "-shm")):
            raise ValueError("unresolved gate journal")
    if not present:
        raise ValueError("missing independent supervisor storage")
    return present


def _legacy(home, path, saved):
    if path != gates(home)[0] or saved[0] != str(home):
        raise ValueError("isolated supervisor copy")
    if len(saved) == 4:
        primary, standby = stores(home)
        _require(primary)
        _require(home/"supervisor"/"state")
        if (saved != [str(home), _identity(home), _identity(path), _identity(primary)]
                or standby.exists() or standby.is_symlink()):
            raise ValueError("invalid legacy binding")
        base = home
    elif len(saved) == 6 and saved[1] == _identity(path):
        base = Path(saved[2])
        if saved[3:] != [_identity(base), *map(_identity, stores(base))]:
            raise ValueError("invalid legacy binding")
    else:
        raise ValueError("invalid legacy gate")
    migration_snapshot(base)
    for source in stores(base):
        if source.exists():
            with closing(sqlite3.connect(_require(source), uri=True)) as record:
                if record.execute("PRAGMA user_version").fetchone() != (0,):
                    raise ValueError("retired legacy gate")


def _read_gates(db, home, paths, exclusive):
    records = []
    legacy = False
    for index, path in enumerate(paths):
        schema = f"peer{index}" if index else "main"
        [(binding,)] = db.execute(f"SELECT binding FROM {schema}.gate").fetchall()
        saved = json.loads(binding)
        if saved[0] != str(home):
            raise ValueError("isolated supervisor copy")
        if db.execute(f"SELECT 1 FROM {schema}.sqlite_schema WHERE type='table' AND name='slot'").fetchone():
            if db.execute(f"SELECT * FROM {schema}.slot").fetchall() != [(str(path), _identity(path))]:
                raise ValueError("isolated supervisor copy")
        elif exclusive:
            _legacy(home, path, saved)
            legacy = True
        else:
            raise ValueError("legacy gate requires restart")
        records.append(binding)
    if len(set(records)) != 1:
        raise ValueError("divergent or retired gate")
    if len(paths) < 2 and not legacy:
        raise ValueError("missing independent gate quorum")
    return records[0], legacy


@contextmanager
def gate(home, exclusive):
    # Stable order keeps a replacement serialized with in-flight readers even
    # when the first member is missing. Never attach a lower slot out of order.
    for _ in range(4):
        paths = _available(home)
        with closing(sqlite3.connect(_require(paths[0]), uri=True, timeout=30)) as db, db:
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("unsafe gate")
            db.execute("PRAGMA synchronous=FULL")
            for index, path in enumerate(paths[1:], 1):
                _attach(db, path, f"peer{index}")
            db.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN")
            binding, legacy = _read_gates(db, home, paths, exclusive)
            if paths != _available(home):
                continue
            if len(paths) < 3:
                if not exclusive:
                    raise ValueError("missing independent gate")
                for path in gates(home):
                    if path not in paths:
                        _publish_gate(path, binding)
                continue
            if legacy:
                db.execute("CREATE TABLE main.slot(path TEXT, identity TEXT)")
                db.execute("INSERT INTO main.slot VALUES(?,?)", (str(paths[0]), _identity(paths[0])))
            saved = json.loads(binding)
            if len(saved) == 4 and legacy:
                yield db, home, True
                return
            if legacy:
                # Commit the downgrade barrier with the gate conversion, before
                # opening the authority databases again for normal takeover.
                for index, source in enumerate(stores(Path(saved[2]))):
                    schema = f"upgrade{index}"
                    _attach(db, source, schema)
                    db.execute(f"PRAGMA {schema}.user_version=2")
                saved[1] = secrets.token_hex(32)
                _update_route(db, json.dumps(saved))
                continue
            if len(saved) != 6:
                raise ValueError("invalid gate binding")
            base = Path(saved[2])
            missing = False
            for path, expected in zip((base, *stores(base)), saved[3:], strict=True):
                if path.is_symlink() or path.parent.is_symlink():
                    raise ValueError("unsafe storage location")
                if not path.exists():
                    if not exclusive or any(path.with_name(path.name+s).exists()
                                            for s in ("-journal", "-wal", "-shm")):
                        raise ValueError("missing independent supervisor storage")
                    missing = True
                elif _identity(path) != expected:
                    raise ValueError("isolated supervisor copy")
            if exclusive:
                saved[1] = secrets.token_hex(32)
                _update_route(db, json.dumps(saved))
            yield db, base, missing
            return
    raise ValueError("unstable gate membership")


def migration_snapshot(base):
    """Require agreement of all surviving pinned records under the exclusive gate."""
    rows = []
    for path in stores(base):
        if path.exists():
            with closing(sqlite3.connect(_require(path), uri=True)) as db:
                rows.append(_row(db, "main"))
    if not rows or rows[0] is None or rows[0] != rows[-1]:
        raise ValueError("missing or divergent authority")
    token, snapshot, file_id = rows[0]
    state = base/"supervisor"/"state"
    if not state.exists() and any(state.with_name("state"+suffix).exists()
                                  for suffix in ("-journal", "-wal", "-shm")):
        raise ValueError("unresolved supervisor journal")
    if state.is_symlink() or state.parent.is_symlink():
        raise ValueError("unsafe supervisor location")
    if state.exists():
        with closing(sqlite3.connect(_require(state), uri=True)) as db:
            if (_identity(state) != file_id or
                    db.execute("SELECT token,snapshot FROM state WHERE id=1").fetchone() != (token, snapshot)):
                raise ValueError("stale supervisor state")
    return snapshot


def _row(db, schema):
    row = db.execute(f"SELECT token,snapshot,file_id FROM {schema}.state WHERE id=1").fetchone()
    if row and row[0] == "retired":
        raise ValueError("retired authority")
    return row


def _pair(db, base, schema):
    _attach(db, stores(base)[1], "standby")
    row = _row(db, schema)
    if not row or row != _row(db, "standby"):
        raise ValueError("divergent authority")
    return row


def _attach(db, path, schema):
    db.execute(f"ATTACH DATABASE ? AS {schema}", (_require(path),))
    if (db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",)
            or db.execute(f"PRAGMA {schema}.synchronous").fetchone()[0] < 2):
        raise ValueError("unsafe supervisor storage")


def _match(db, base, schema):
    path = base/"supervisor"/"state"
    _attach(db, path, "guard")
    row = _pair(db, base, schema)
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
        for schema in ("guard", "authority", "standby"):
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
                for schema in ("main", "guard", "standby"):
                    db.execute(f"UPDATE {schema}.state SET token=? WHERE id=1", (token,))
        else:
            if any((directory/("state"+suffix)).exists() for suffix in ("-journal", "-wal", "-shm")):
                raise ValueError("unresolved supervisor journal")
            directory.mkdir(exist_ok=True)
            snapshot = _pair(db, base, "main")[1]
            with TemporaryDirectory(dir=directory) as tmp:
                fresh = Path(tmp)/"state"
                with closing(sqlite3.connect(fresh)) as new, new:
                    new.execute("CREATE TABLE state(id INTEGER PRIMARY KEY, token TEXT, snapshot TEXT)")
                    new.execute("INSERT INTO state VALUES(1,?,?)", (token, snapshot))
                # Invalidate the former session before publication. An interrupted
                # installation with no destination can safely issue another token.
                with db:
                    for schema in ("main", "standby"):
                        db.execute(f"UPDATE {schema}.state SET token=?,file_id=? WHERE id=1",
                                   (token, _identity(fresh)))
                os.link(fresh, path)
    return token, snapshot
