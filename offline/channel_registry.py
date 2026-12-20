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


@dataclass
class Registry:
    path: Path
    identity: str
    receipt: str

    @classmethod
    def provision(cls, path, identity, key, checkpoint):
        channel._hex(identity, 64)
        row = (1, "enroll", _fingerprint(key), channel._hex(checkpoint, 96))
        path.touch(exist_ok=False)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE history(seq INTEGER PRIMARY KEY, event TEXT NOT NULL, "
                       "fingerprint TEXT NOT NULL, checkpoint TEXT NOT NULL)")
            append_only(db, "history", "seq")
            db.execute("INSERT INTO history VALUES (?,?,?,?)", row)
        return cls(path, identity, _receipt(identity, [row]))

    @contextmanager
    def _history(self, write=False):
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("missing channel registry")
        mode = "rw" if write else "ro"
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=" + mode, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("rollback journal required")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            rows = db.execute("SELECT seq,event,fingerprint,checkpoint FROM history ORDER BY seq").fetchall()
            if not rows or self.receipt != _receipt(self.identity, rows):
                raise ValueError("stale or foreign channel registry")
            count = len(rows)
            yield rows
            if write and len(rows) > count:
                db.execute("INSERT INTO history VALUES (?,?,?,?)", rows[-1])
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
        if path.resolve().parent == self.path.resolve().parent:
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
