"""Operator-owned channel history. The custodian receives read-only access."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha384
import json
from pathlib import Path
import sqlite3

from offline import custody_channel as channel
from offline.witness import append_only


def _fingerprint(key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("dedicated 32-byte key required")
    return sha384(b"flowaxis-channel-key-v1" + key).hexdigest()


def _receipt(identity, rows):
    data = json.dumps(["flowaxis-channel-history-v1", identity, rows], separators=(",", ":"))
    return sha384(data.encode()).hexdigest()


def _validate_successor(rows):
    # The surviving receipt authenticates the prefix. Check the one unpinned event.
    seq, event, fingerprint, pin = rows[-1]
    _, last, key, previous = rows[-2]
    channel._hex(fingerprint, 96)
    channel._hex(pin, 96)
    if event in ("rotate", "recover"):
        valid = pin == previous and all(row[2] != fingerprint for row in rows[:-1])
    elif event == "revoke":
        valid = pin == previous and fingerprint == key
    else:
        valid = (event in ("prepare", "confirm") and fingerprint == key
                 and all(row[3] != pin for row in rows[:-1]))
    if not valid or seq != len(rows) or (last == "revoke") != (event == "recover"):
        raise ValueError("invalid operator transition")


def _paths(path, mirrors):
    paths = (path, *mirrors)
    if mirrors and (len(mirrors) != 2 or len({p.resolve().parent for p in paths}) != 3):
        raise ValueError("two separate registry mirrors required")
    return paths


def _initialize(path, identity, slot):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE history(seq INTEGER PRIMARY KEY, event TEXT NOT NULL, "
                   "fingerprint TEXT NOT NULL, checkpoint TEXT NOT NULL)")
        append_only(db, "history", "seq")
        if slot:
            db.execute("CREATE TABLE binding(id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT, slot TEXT)")
            db.execute("INSERT INTO binding VALUES (1,?,?)", (identity, slot))
            append_only(db, "binding", "id")


@contextmanager
def _open(paths, identity, slots, write=False):
    mode = "rw" if write else "ro"
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError("missing channel registry or mirror")
    uris = [p.resolve().as_uri() + "?mode=" + mode for p in paths]
    with closing(sqlite3.connect(uris[0], uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        schemas = ("main", "east", "west")[:len(paths)]
        for schema, uri in zip(schemas[1:], uris[1:], strict=True):
            db.execute(f"ATTACH DATABASE ? AS {schema}", (uri,))
        for schema in schemas:
            if db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",):
                raise ValueError("rollback journal required")
            if write:
                db.execute(f"PRAGMA {schema}.synchronous=FULL")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        history = None
        for schema, slot in zip(schemas, slots, strict=True):
            bound = db.execute(f"SELECT 1 FROM {schema}.sqlite_schema WHERE name='binding'").fetchone()
            if bool(bound) != bool(slot) or (slot and db.execute(
                    f"SELECT identity,slot FROM {schema}.binding").fetchall() != [(identity, slot)]):
                raise ValueError("wrong registry profile or mirror")
            rows = db.execute(f"SELECT seq,event,fingerprint,checkpoint FROM {schema}.history ORDER BY seq").fetchall()
            if history is not None and rows != history:
                raise ValueError("registry mirrors diverge")
            history = rows
        yield db, schemas, history


def _append(db, schemas, row):
    for schema in schemas:
        db.execute(f"INSERT INTO {schema}.history VALUES (?,?,?,?)", row)


_SLOTS = ("operator", "east", "west")


@dataclass
class Registry:
    path: Path
    identity: str
    receipt: str
    mirrors: tuple = ()

    @classmethod
    def provision(cls, path, identity, key, checkpoint, *, mirrors=()):
        channel._hex(identity, 64)
        row = (1, "enroll", _fingerprint(key), channel._hex(checkpoint, 96))
        paths = _paths(path, mirrors)
        slots = _SLOTS if mirrors else (None,)
        if any(p.exists() for p in paths):
            raise FileExistsError("fresh registry paths required")
        for target, slot in zip(paths, slots, strict=True):
            _initialize(target, identity, slot)
        with _open(paths, identity, slots, write=True) as (db, schemas, rows):
            _append(db, schemas, row)
        return cls(path, identity, _receipt(identity, [row]), tuple(mirrors))

    @classmethod
    def recover_receipt(cls, path, identity, previous, *, mirrors):
        """Read-only reconciliation of one lost acknowledgement, never a new enrollment."""
        if not mirrors:
            raise ValueError("both registry mirrors required")
        with _open(_paths(path, mirrors), identity, _SLOTS) as (_, _, rows):
            if len(rows) < 2 or _receipt(identity, rows[:-1]) != previous:
                raise ValueError("expected immediate predecessor receipt")
            _validate_successor(rows)
            current = _receipt(identity, rows)
        return cls(path, identity, current, tuple(mirrors))

    @classmethod
    def restore(cls, path, identity, receipt, *, mirrors):
        """Rebuild only the operator file from agreeing mirrors and a trusted current receipt."""
        if not mirrors:
            raise ValueError("both registry mirrors required")
        _paths(path, mirrors)
        with _open(mirrors, identity, _SLOTS[1:]) as (_, _, rows):
            if not rows or _receipt(identity, rows) != receipt:
                raise ValueError("stale or foreign registry mirrors")
            _initialize(path, identity, _SLOTS[0])
            with _open((path,), identity, _SLOTS[:1], write=True) as (db, schemas, _):
                for row in rows:
                    _append(db, schemas, row)
        restored = cls(path, identity, receipt, tuple(mirrors))
        with restored._history():
            return restored

    @contextmanager
    def _history(self, write=False):
        paths = _paths(self.path, self.mirrors)
        slots = _SLOTS if self.mirrors else (None,)
        with _open(paths, self.identity, slots, write) as (db, schemas, rows):
            if not rows or self.receipt != _receipt(self.identity, rows):
                raise ValueError("stale or foreign channel registry")
            count = len(rows)
            yield rows
            if write and len(rows) > count:
                _validate_successor(rows)
                _append(db, schemas, rows[-1])
        if write:
            self.receipt = _receipt(self.identity, rows)

    @staticmethod
    def _active(rows, key):
        _, event, fingerprint, checkpoint = rows[-1]
        if event == "revoke" or (key is not None and _fingerprint(key) != fingerprint):
            raise ValueError("inactive channel key")
        return checkpoint

    def checkpoint(self):
        with self._history() as rows:
            return self._active(rows, None)

    def _change(self, event, old, new):
        with self._history(write=True) as rows:
            seq, last, fingerprint, checkpoint = rows[-1]
            if event == "recover":
                if last != "revoke":
                    raise ValueError("revoke before recovery")
            else:
                self._active(rows, old)
            if event != "revoke":
                fingerprint = _fingerprint(new)
                if any(row[2] == fingerprint for row in rows):
                    raise ValueError("channel key reuse")
            rows.append((seq+1, event, fingerprint, checkpoint))

    def rotate(self, current, successor):
        _fingerprint(current)
        self._change("rotate", current, successor)

    def revoke(self):
        """Trusted offline operator only. No possession of the lost key required."""
        self._change("revoke", None, None)

    def recover(self, successor):
        self._change("recover", None, successor)

    def serve(self, reader, writer, key, path):
        if any(path.resolve().parent == p.resolve().parent for p in (self.path, *self.mirrors)):
            raise ValueError("separate registry storage required")
        with self._history() as rows:
            pin = self._active(rows, key)
            channel.serve(reader, writer, key, path, self.identity, binding=self.receipt, checkpoint=pin)

    def call(self, reader, writer, key, *request):
        if request[1] != self.identity:
            raise ValueError("foreign custodian")
        with self._history(write=True) as rows:
            pin = self._active(rows, key)
            reply, successor = channel.call(reader, writer, key, pin, *request, binding=self.receipt)
            if successor != pin:
                if request[0] not in ("prepare", "confirm") or any(r[3] == successor for r in rows):
                    raise ValueError("unexpected checkpoint change")
                rows.append((len(rows)+1, request[0], rows[-1][2], successor))
        return reply
