"""Offline supervisor primitives. Keep the journal and the time signer outside the witness."""
from base64 import b64encode
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3
import time

from offline.guard import CLOCK_DOMAIN, LEASE, SKEW
from offline.witness import append_only
from tools.signed_evidence import sign_message


class Sample:
    """One bounded UTC sample from a trusted source, never from a client request."""
    def __init__(self, epoch, *, deadline=None):
        if type(epoch) is not int or epoch <= 0:
            raise ValueError("invalid UTC sample")
        self.epoch = epoch
        self.start = time.monotonic()
        self.deadline = deadline

    def now(self):
        elapsed = time.monotonic() - self.start
        if not 0 <= elapsed < LEASE or (self.deadline is not None and self.start + elapsed >= self.deadline):
            raise ValueError("UTC sample expired")
        return self.epoch + int(elapsed)

    def grant(self, identity, challenge, key):
        if not challenge.startswith(identity + "/") or not re.fullmatch("[a-f0-9]{64}", challenge.split("/", 1)[1]):
            raise ValueError("foreign challenge")
        epoch = self.now()
        signature = sign_message(f"{challenge}/{epoch}".encode(), key, CLOCK_DOMAIN)
        return dict(epoch=epoch, signature=b64encode(signature).decode())


def receipt(identity, previous, digest, epoch):
    return sha256(json.dumps([identity, previous, digest, epoch], separators=(",", ":")).encode()).hexdigest()


class Journal:
    """One supervisor owns the current receipt. Never infer it from a restored file."""
    def __init__(self, path, identity, tip, clock):
        self.path = path
        self.identity = identity
        self.tip = tip
        self.clock = clock

    @classmethod
    def provision(cls, path, identity, initial, clock):
        if not all(re.fullmatch("[a-f0-9]{64}", s) for s in (identity, initial)):
            raise ValueError("invalid enrollment")
        epoch = clock.now()
        tip = receipt(identity, "", initial, epoch)
        path.touch(exist_ok=False)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE entries(seq INTEGER PRIMARY KEY, digest TEXT NOT NULL, "
                       "epoch INTEGER NOT NULL, tip TEXT NOT NULL)")
            append_only(db, "entries", "seq")
            db.execute("INSERT INTO entries VALUES (1,?,?,?)", (initial, epoch, tip))
        return cls(path, identity, tip, clock)

    def advance(self, identity, before, after, epoch):
        if (identity != self.identity or type(epoch) is not int
                or not re.fullmatch("[a-f0-9]{64}", after)
                or self.path.is_symlink() or not self.path.is_file()):
            raise ValueError("invalid checkpoint request")
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            tip, seen, last, floor = "", set(), None, 0
            for index, (seq, digest, stamp, stored) in enumerate(
                    db.execute("SELECT * FROM entries ORDER BY seq"), 1):
                tip = receipt(identity, tip, digest, stamp)
                if seq != index or tip != stored or stamp < floor or (digest != last and digest in seen):
                    raise ValueError("invalid checkpoint history")
                seen.add(digest)
                last, floor = digest, stamp
            now = self.clock.now()
            if (not last or tip != self.tip or before != last or epoch < floor
                    or abs(epoch-now) > SKEW or (after != last and after in seen)):
                raise ValueError("stale checkpoint or clock")
            if after != last or epoch > floor:
                tip = receipt(identity, tip, after, epoch)
                db.execute("INSERT INTO entries(digest,epoch,tip) VALUES (?,?,?)", (after, epoch, tip))
        self.tip = tip
        return tip
