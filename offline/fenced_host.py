"""Offline supervisor with session fencing and retained trust-domain recovery."""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from threading import local
from typing import Callable
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from offline import control_recovery as controls, host_recovery as host, supervisor_custody as custody
from offline import intent_custody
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


def _session(home, base, token):
    held = local()

    @contextmanager
    def enter():
        # Nested confirmation must not queue behind a waiting exclusive restart.
        if getattr(held, "active", False):
            yield
            return
        with custody.gate(home, False) as (_, active, _):
            if base != active:
                raise ValueError("stale writer session")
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


def resume(base, escrow, journals, *, migrate=False):
    """Follow the committed storage route, even after loss of the original directory."""
    home = base.resolve()
    with custody.gate(home, True) as (db, active, missing):
        if migrate or missing:
            _migrate(db, home, active, escrow, journals)
        else:
            return _resume(home, active, escrow, journals)
    # Commit the routing change before a keeper can sign a rebuild. A crash here
    # leaves the next ordinary restart on the new route, with the old one fenced.
    with custody.gate(home, True) as (_, active, missing):
        if missing:
            raise ValueError("incomplete migration target")
        return _resume(home, active, escrow, journals)


def _migrate(db, home, active, escrow, journals):
    saved = custody.migration_snapshot(active)
    target = home.with_name("storage-" + secrets.token_hex(16))
    target.mkdir()
    custody.domain(target).mkdir()
    custody.seed(target, saved)
    custody.takeover(target)
    pair = journals()
    _restore(target, escrow, lambda: pair, json.loads(saved))
    with _Trust.open(target/"vault", journals)._live() as (_, policy, seq, receipt, _, pending):
        identity = json.loads(policy)[0]
        _verify_tail(escrow, identity, pair, seq, receipt, pending)
    custody.activate(db, home, active, target)


def _verify_tail(escrow, identity, pair, seq, receipt, pending):
    # Archive verification covers the confirmed prefix. Check every later
    # deposit before retiring a source, without asking either keeper to sign.
    if not pending:
        if any(len(journal) != seq for journal in pair):
            raise ValueError("unreserved keeper deposit")
        return
    rows = escrow.reconstruct(identity, receipt, tuple(j[:seq] for j in pair))
    rebuild = host.registry._rebuild_row(rows)
    if pending != [(seq+1, host.registry._intent(identity, receipt, rebuild))]:
        escrow.pending(identity, rows, pair, pending[0][1])
        return
    rows.append(rebuild)
    expected = intent_custody._statement(identity, rows)
    for signer, journal in zip(escrow.signers(identity, rows), pair, strict=True):
        if len(journal) == seq:
            continue
        if len(journal) != seq+1 or journal[-1][0] != expected:
            raise ValueError("unexpected rebuild deposit")
        intent_custody.verify_armor(expected, journal[-1][1], signer, intent_custody.DOMAIN)


def _resume(home, base, escrow, journals):
    token, saved = custody.takeover(base)
    _restore(base, escrow, journals, json.loads(saved))
    owner = host._restart(base/"host", _Trust.open(base/"vault", journals), escrow, journals)
    owner.export_trust = replace(owner.export_trust, session=_session(home, base, token))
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
