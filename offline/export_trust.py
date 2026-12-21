"""Offline export pins. The supervisor supplies two protected live stores and a fixed root."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha384
import json
from pathlib import Path
import secrets
import sqlite3

from offline import channel_registry as registry
from offline.intent_custody import Escrow
from offline.witness import append_only


def _policy(owner):
    escrow = owner.escrow
    if not owner.mirrors or not isinstance(escrow, Escrow):
        raise ValueError("mirrored signed registry required")
    return json.dumps([owner.identity, escrow.keys, escrow.reserves, escrow.authority],
                      separators=(",", ":"))


def _root(policy, salt):
    return sha384(("flowaxis-export-trust-v1/" + salt + policy).encode()).hexdigest()


def _initialize(path, slot, policy, salt, pins, pending=()):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE scope(id INTEGER PRIMARY KEY, slot INTEGER, policy TEXT, salt TEXT)")
        db.execute("INSERT INTO scope VALUES(1,?,?,?)", (slot, policy, salt))
        db.execute("CREATE TABLE pins(seq INTEGER PRIMARY KEY, receipt TEXT, digest TEXT)")
        db.execute("CREATE TABLE pending(seq INTEGER PRIMARY KEY, intent TEXT)")
        for table, key in (("scope", "id"), ("pins", "seq"), ("pending", "seq")):
            append_only(db, table, key)
        db.executemany("INSERT INTO pins VALUES(?,?,?)", pins)
        db.executemany("INSERT INTO pending VALUES(?,?)", pending)


@dataclass(frozen=True)
class References:
    identity: str
    escrow: Escrow
    sequence: int
    receipt: str
    digest: str


@dataclass(frozen=True)
class ExportTrust:
    paths: tuple[Path, Path]
    root: str

    _writers = ("main", "peer")

    def _separate(self, paths):
        domains = {p.parent.resolve() for p in self.paths}
        if len(self.paths) != 2 or len(domains) != 2 or any(p.parent.resolve() in domains for p in paths):
            raise ValueError("separate live reference stores required")

    @classmethod
    def enroll(cls, paths, owner, replicas, digest, *, protected=False):
        """One-time supervised enrollment at an independently pinned commit."""
        if owner.export_trust is not None:
            raise ValueError("already enrolled")
        policy = _policy(owner)
        salt = ("managed-v2/" if protected else "") + secrets.token_hex(32)
        trust = cls(tuple(paths), _root(policy, salt))
        replicas = tuple(replicas)
        trust._separate((*replicas, owner.path, *owner.mirrors))
        if any(p.exists() for p in trust.paths):
            raise FileExistsError("fresh reference paths required")
        with owner._history() as rows:
            owner._policy(rows)
            trust._check_exports(owner, replicas, digest)
            for slot, path in enumerate(trust.paths):
                _initialize(path, slot, policy, salt, [(len(rows), owner.receipt, digest)])
        owner.export_trust = trust
        return trust

    @staticmethod
    def _check_exports(owner, replicas, digest):
        _, failed = owner.escrow.recover_replicas(replicas, owner.identity, owner.receipt, digest)
        if failed:
            raise ValueError("verify all replicas before advancing trust")

    @contextmanager
    def _live(self, write=False):
        self._separate(())
        if any(p.is_symlink() or not p.is_file() for p in self.paths):
            raise ValueError("missing live reference store")
        mode = "?mode=rw" if write else "?mode=ro"
        first, second = (p.resolve().as_uri() + mode for p in self.paths)
        with closing(sqlite3.connect(first, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("ATTACH DATABASE ? AS peer", (second,))
            for schema in ("main", "peer"):
                if db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",):
                    raise ValueError("rollback journals required")
                if write:
                    db.execute(f"PRAGMA {schema}.synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            for slot, schema in enumerate(("main", "peer")):
                role, policy, salt = db.execute(f"SELECT slot,policy,salt FROM {schema}.scope WHERE id=1").fetchone()
                if role != slot or _root(policy, salt) != self.root:
                    raise ValueError("foreign reference store")
            for table in ("pins", "pending"):
                for left, right in (("main", "peer"), ("peer", "main")):
                    if db.execute(f"SELECT * FROM {left}.{table} EXCEPT SELECT * FROM {right}.{table} LIMIT 1").fetchone():
                        raise ValueError("reference histories diverged")
            seq, receipt, digest = db.execute("SELECT * FROM main.pins ORDER BY seq DESC LIMIT 1").fetchone()
            pending = db.execute("SELECT * FROM main.pending WHERE seq>?", (seq,)).fetchall()
            yield db, policy, seq, receipt, digest, pending

    def reserve(self, owner, intent):
        """Called before keeper deposits. Only the original operation can retry."""
        self._separate((owner.path, *owner.mirrors))
        with self._live(write=True) as (db, saved, seq, receipt, _, pending):
            if saved != _policy(owner) or receipt != owner.receipt:
                raise ValueError("stale reference writer")
            if pending == [(seq+1, intent)]:
                return
            if pending:
                raise ValueError("competing intent")
            for schema in self._writers:
                db.execute(f"INSERT INTO {schema}.pending VALUES(?,?)", (seq+1, intent))

    def confirm(self, owner, replicas, digest):
        replicas = tuple(replicas)
        self._separate((*replicas, owner.path, *owner.mirrors))
        with owner._history() as rows:
            self._check_exports(owner, replicas, digest)
            with self._live(write=True) as (db, policy, seq, receipt, current, pending):
                if policy != _policy(owner):
                    raise ValueError("foreign owner")
                if not pending and (seq, receipt, current) == (len(rows), owner.receipt, digest):
                    return
                if (len(rows) != seq+1 or registry._receipt(owner.identity, rows[:-1]) != receipt
                        or pending != [(seq+1, registry._intent(owner.identity, receipt, rows[-1]))]):
                    raise ValueError("expected exact reserved successor")
                for schema in self._writers:
                    db.execute(f"INSERT INTO {schema}.pins VALUES(?,?,?)", (len(rows), owner.receipt, digest))

    def pending_intent(self, owner):
        """Only for retry against the exact committed predecessor."""
        with owner._history() as rows, self._live() as (_, policy, seq, receipt, _, pending):
            if (policy != _policy(owner) or receipt != owner.receipt or seq != len(rows)
                    or len(pending) != 1 or pending[0][0] != seq+1):
                raise ValueError("no matching reservation")
            return pending[0][1]

    def recover(self, replicas, *, expected=None, minimum=1):
        """Recover lost working pins. Reject stale supplied pins even if all replicas agree."""
        replicas = tuple(replicas)
        self._separate(replicas)
        with self._live() as (_, policy, seq, receipt, digest, pending):
            if type(minimum) is not int or not 1 <= minimum <= seq:
                raise ValueError("reference generation below trusted floor")
            if pending:
                raise ValueError("pending reference transition")
            if expected is not None and expected != (receipt, digest):
                raise ValueError("stale working references")
            identity, keys, reserves, authority = json.loads(policy)
            escrow = Escrow(tuple(keys), None, tuple(reserves), authority)
            pair, failed = escrow.recover_replicas(replicas, identity, receipt, digest)
            if len(pair[0]) != seq:
                raise ValueError("wrong reference sequence")
            return References(identity, escrow, seq, receipt, digest), pair, failed
