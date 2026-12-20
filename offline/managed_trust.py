"""Supervisor-owned export storage. No caller-supplied hashes, paths per generation or counters."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha384
from pathlib import Path
import secrets
from typing import Callable

from offline import channel_registry as registry, control_recovery
from offline.export_trust import ExportTrust, _initialize, _policy


def _floors(base):
    return tuple(base / name / "floor.db" for name in ("control-a", "control-b"))


def _archives(base, receipt):
    registry.channel._hex(receipt, 96)
    return tuple(base / name / receipt for name in ("archive-a", "archive-b"))


def _publish(base, owner, journals):
    paths = _archives(base, owner.receipt)
    pair = journals()
    for path in paths:
        if path.is_symlink():
            raise ValueError("unexpected archive link")
        if not path.exists():
            owner.escrow.archive_exports(path, owner.identity, owner.receipt, pair)
    return paths, sha384(paths[0].read_bytes()).hexdigest()


@dataclass(frozen=True)
class ManagedTrust(ExportTrust):
    base: Path
    journals: Callable
    protected: bool = False
    _writers = ("main", "peer", "east", "west")

    @staticmethod
    def _seal(base):
        return base / "root"

    @classmethod
    def start(cls, base, owner, journals):
        """Provision once under a new supervisor directory."""
        base = base.resolve()
        base.mkdir()
        for name in ("control-a", "control-b", "east", "west", "archive-a", "archive-b"):
            (base / name).mkdir()
        paths, digest = _publish(base, owner, journals)
        floors = ExportTrust.enroll(_floors(base), owner, paths, digest, protected=True)
        with floors._live(write=True) as (db, *_):
            for schema in ("main", "peer"):
                control_recovery.routes_table(db, schema)
            control_recovery.create(cls._seal(base), floors.root, db)
        return cls.resume(base, owner, journals)

    @classmethod
    def open(cls, base, journals=None):
        base = base.resolve()
        root = cls._seal(base)
        if root.is_symlink() or not root.is_file():
            raise ValueError("missing supervisor root")
        if root.stat().st_size == 96:
            # Closed legacy enrollments have a static hex root and no repair authority.
            return cls(_floors(base), registry.channel._hex(root.read_text(encoding="ascii"), 96), base, journals)
        return cls(_floors(base), control_recovery.read_root(root), base, journals, True)

    @classmethod
    def resume(cls, base, owner, journals):
        """Reconnect an existing registry and retry a lost publication acknowledgement."""
        trust = cls.open(base, journals)
        with trust._live() as (_, policy, _, receipt, _, pending):
            if _policy(owner) != policy:
                raise ValueError("foreign supervisor")
        owner.export_trust = trust
        if pending:
            with registry._open(registry._paths(owner.path, owner.mirrors), owner.identity,
                                registry._SLOTS) as (_, _, rows):
                current = registry._receipt(owner.identity, rows)
                if current != receipt and (registry._receipt(owner.identity, rows[:-1]) != receipt
                        or registry._intent(owner.identity, receipt, rows[-1]) != pending[0][1]):
                    raise ValueError("unexpected pending registry state")
            owner.receipt = current
            if current == receipt:
                owner.reconcile_deposits(journals(), trust.pending_intent(owner))
            else:
                trust.after_commit(owner)
        refs, _, _ = trust.recover()
        owner.receipt = refs.receipt
        with owner._history():
            return trust

    def _work(self, db, policy):
        # Both protected floors are already locked and their histories agree.
        routes = [db.execute(f"SELECT * FROM {s}.routes ORDER BY id DESC LIMIT 1").fetchone()
                  for s in ("main", "peer")]
        if routes[0] != routes[1]:
            raise ValueError("reference routes diverged")
        version, east, west = routes[0] or (0, None, None)
        names = [east, west]
        salt = db.execute("SELECT salt FROM main.scope WHERE id=1").fetchone()[0]
        for slot, schema in enumerate(("east", "west")):
            directory = self.base / schema
            if directory.is_symlink() or not directory.is_dir() or directory.resolve().parent != self.base:
                raise ValueError("missing reference directory")
            name = names[slot]
            path = directory / registry.channel._hex(name, 32) if name else None
            if path is not None and path.is_symlink():
                raise ValueError("unexpected reference link")
            if path is None or not path.exists():
                names[slot] = secrets.token_hex(16)
                path = directory / names[slot]
                _initialize(path, slot, policy, salt, db.execute("SELECT * FROM main.pins").fetchall(),
                            db.execute("SELECT * FROM main.pending").fetchall())
            db.execute(f"ATTACH DATABASE ? AS {schema}", (path.as_uri() + "?mode=rw",))
            if (db.execute(f"PRAGMA {schema}.journal_mode").fetchone() != ("delete",)
                    or db.execute(f"PRAGMA {schema}.synchronous").fetchone()[0] < 2):
                raise ValueError("unsafe reference storage")
            if db.execute(f"SELECT * FROM {schema}.scope").fetchall() != [(1, slot, policy, salt)]:
                raise ValueError("wrong reference slot")
            for table in ("pins", "pending"):
                if (db.execute(f"SELECT * FROM {schema}.{table} ORDER BY seq").fetchall()
                        != db.execute(f"SELECT * FROM main.{table} ORDER BY seq").fetchall()):
                    raise ValueError("working history differs from protected floor")
        if names != [east, west]:
            for schema in ("main", "peer"):
                db.execute(f"INSERT INTO {schema}.routes VALUES(?,?,?)", (version+1, *names))

    def _checkpoint(self, db, *, advance=False):
        control_recovery.checkpoint(db, self._seal(self.base), self.root, advance=advance)

    @contextmanager
    def _live(self, write=False):
        if self.protected:
            control_recovery.restore_missing(self.base, self.paths, self.root, self._seal(self.base))
        with super()._live(write=True) as state:
            salt = state[0].execute("SELECT salt FROM main.scope WHERE id=1").fetchone()[0]
            if self.protected != salt.startswith("managed-v2/"):
                raise ValueError("wrong supervisor profile")
            if self.protected:
                self._checkpoint(state[0])
            self._work(state[0], state[1])
            yield state
            if self.protected:
                self._checkpoint(state[0], advance=True)

    def ready(self, owner):
        with self._live() as (_, policy, _, receipt, _, pending):
            if pending or receipt != owner.receipt or policy != _policy(owner):
                raise ValueError("unconfirmed managed registry")

    def reserve(self, owner, intent):
        if self.journals is None:
            raise ValueError("read-only supervisor")
        super().reserve(owner, intent)

    def after_commit(self, owner):
        paths, digest = _publish(self.base, owner, self.journals)
        self.confirm(owner, paths, digest)

    def recover(self):
        with self._live() as (_, _, seq, receipt, digest, pending):
            if pending:
                raise ValueError("pending reference transition")
        return super().recover(_archives(self.base, receipt), expected=(receipt, digest), minimum=seq)
