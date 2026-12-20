"""Offline supervisor with session fencing and retained trust-domain recovery."""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from threading import local
from typing import Callable
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from offline import control_recovery as controls, host_recovery as host, supervisor_custody as custody
from offline.export_trust import _initialize, _root
from offline.managed_trust import _archives, _floors


def _snapshot(db):
    policy, salt = db.execute("SELECT policy,salt FROM main.scope WHERE id=1").fetchone()
    routes = db.execute("SELECT * FROM seal.routes ORDER BY id").fetchall()
    seals = db.execute("SELECT * FROM seal.checkpoints ORDER BY id").fetchall()
    return json.dumps([policy, salt, controls._history(db, "main"), routes, seals], separators=(",", ":"))


@dataclass(frozen=True)
class _Trust(host._RetainedTrust):
    session: Callable = nullcontext

    @contextmanager
    def _live(self, write=False):
        with self.session(), super()._live(write) as state:
            yield state

    def after_commit(self, owner):
        with self.session():
            super().after_commit(owner)

    def _checkpoint(self, db, *, advance=False):
        super()._checkpoint(db, advance=advance)
        custody.checkpoint(db, self.base.parent, _snapshot(db), advance)


def _session(base, token):
    held = local()

    @contextmanager
    def enter():
        # Nested confirmation must not queue behind a waiting exclusive restart.
        if getattr(held, "active", False):
            yield
            return
        with custody.gate(base, False):
            custody.check_session(base, token)
            held.active = True
            try:
                yield
            finally:
                held.active = False
    return enter


def start(base, identity, key, checkpoint, escrow, journals):
    base = base.resolve()
    base.mkdir()
    (base/"anchor").mkdir()
    custody.domain(base).mkdir()
    owner = host._provision(base, identity, key, checkpoint, escrow, journals)
    with owner.export_trust._live() as (db, *_):
        snapshot = _snapshot(db)
    custody.initialize(base, snapshot)
    return resume(base, escrow, journals)


def resume(base, escrow, journals):
    base = base.resolve()
    with custody.gate(base, True):
        token, saved = custody.takeover(base)
        _restore(base, escrow, journals, json.loads(saved))
        owner = host._restart(base/"host", _Trust.open(base/"vault", journals), escrow, journals)
        owner.export_trust = replace(owner.export_trust, session=_session(base, token))
        return owner


def _restore(base, escrow, journals, saved):
    anchor, vault = base/"anchor", base/"vault"
    for path in (anchor, vault, base/"host"):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError("unsafe recovery location")
    policy, salt, history, routes, seals = saved
    identity, keys, reserves, authority = json.loads(policy)
    if (tuple(keys), tuple(reserves), authority) != (escrow.keys, escrow.reserves, escrow.authority):
        raise ValueError("foreign keeper policy")
    root = _root(policy, salt)
    if seals[-1][1:] != [root, controls._digest(root, history, routes)]:
        raise ValueError("invalid retained checkpoint")
    seal = anchor/"root"
    if seal.is_symlink() or (vault/"root").exists():
        raise ValueError("unexpected root location")
    if seal.exists():
        with closing(controls._open(seal, "ro")) as db:
            if (db.execute("SELECT * FROM checkpoints ORDER BY id").fetchall() != list(map(tuple, seals))
                    or db.execute("SELECT * FROM routes ORDER BY id").fetchall() != list(map(tuple, routes))):
                raise ValueError("stale retained root")
    else:
        if any((anchor/("root"+suffix)).exists() for suffix in ("-journal", "-wal", "-shm")):
            raise ValueError("unresolved root journal")
        anchor.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=anchor) as tmp:
            fresh = Path(tmp)/"root"
            controls.create(fresh, root, None, saved=(seals, routes))
            os.link(fresh, seal)
    if not vault.exists():
        with TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp)/"vault"
            stage.mkdir()
            for slot, path in enumerate(_floors(stage)):
                path.parent.mkdir()
                controls._publish(path, slot, policy, salt, history, routes)
            for slot, name in enumerate(("east", "west")):
                directory = stage/name
                directory.mkdir()
                _initialize(directory/controls._hex(routes[-1][slot+1], 32), slot, policy, salt, *history)
            for name in ("archive-a", "archive-b"):
                (stage/name).mkdir()
            pair = journals()
            for seq, receipt, digest in history[0]:
                first, second = _archives(stage, receipt)
                prefix = tuple(j[:seq] for j in pair)
                if escrow.archive_exports(first, identity, receipt, prefix) != digest:
                    raise ValueError("keeper archive differs from retained digest")
                escrow._write_archive(second, first.read_bytes())
            stage.rename(vault)
