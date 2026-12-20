"""Offline recovery of a fenced operator host from independently retained state."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from offline import channel_registry as registry
from offline.export_trust import _policy
from offline.managed_trust import ManagedTrust, _archives


class _RetainedTrust(ManagedTrust):
    @staticmethod
    def _seal(base):
        return base.parent / "anchor" / "root"


def _paths(host, create=False):
    paths = tuple(host / slot / "registry.db" for slot in registry._SLOTS)
    for path in paths:
        if create:
            path.parent.mkdir()
        if path.parent.is_symlink() or not path.parent.is_dir():
            raise ValueError("unsafe registry directory")
    return paths


def start(base, identity, key, checkpoint, escrow, journals):
    """One-time provisioning. The trusted supervisor owns the three fixed locations."""
    base = base.resolve()
    base.mkdir()
    (base / "anchor").mkdir()
    (base / "anchor" / "restart.db").touch(exist_ok=False)
    return _provision(base, identity, key, checkpoint, escrow, journals)


def _provision(base, identity, key, checkpoint, escrow, journals):
    host = base / "host"
    host.mkdir()
    primary, *mirrors = _paths(host, create=True)
    owner = registry.Registry.provision(primary, identity, key, checkpoint,
                                        mirrors=mirrors, escrow=escrow)
    _RetainedTrust.start(base / "vault", owner, journals)
    return owner


def resume(base, escrow, journals):
    """Reconnect or replace the absent host. Never enroll automatically on restart."""
    base = base.resolve()
    for name in ("anchor", "vault", "host"):
        path = base / name
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError("unsafe recovery location")
    lock = base / "anchor" / "restart.db"
    if lock.is_symlink() or not lock.is_file():
        raise ValueError("missing restart lock")
    with closing(sqlite3.connect(lock.as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        trust = _RetainedTrust.open(base / "vault", journals)
        if not trust.protected:
            raise ValueError("protected checkpoint required")
        return _restart(base / "host", trust, escrow, journals)


def _connect(directory, trust, escrow, policy, receipt):
    primary, *mirrors = _paths(directory)
    identity = json.loads(policy)[0]
    owner = registry.Registry(primary, identity, receipt, tuple(mirrors),
                              escrow=escrow, export_trust=trust)
    if _policy(owner) != policy:
        raise ValueError("foreign keeper policy")
    return owner


def _install(host, trust, escrow, journals):
    with trust._live() as (_, policy, seq, receipt, digest, pending):
        archives = _archives(trust.base, receipt)
    with TemporaryDirectory(dir=host.parent) as tmp:
        stage = Path(tmp) / "replacement"
        stage.mkdir()
        paths = _paths(stage, create=True)
        owner = _connect(stage, trust, escrow, policy, receipt)
        pair, _ = escrow.recover_replicas(archives, owner.identity, receipt, digest)
        rows = escrow.reconstruct(owner.identity, receipt, pair)
        if len(rows) != seq:
            raise ValueError("unexpected archived generation")
        for path, slot in zip(paths, registry._SLOTS, strict=True):
            registry._copy_history(path, owner.identity, slot, rows)
        intent = _rebuild_intent(owner, rows)
        if pending and pending != [(seq+1, intent)]:
            # Complete a signed local change first. External operations stay blocked.
            type(trust).resume(trust.base, owner, journals)
            with owner._history() as current:
                intent = _rebuild_intent(owner, current)
        trust.reserve(owner, intent)
        stage.rename(host)


def _restart(host, trust, escrow, journals):
    if not host.exists():
        _install(host, trust, escrow, journals)
    with trust._live() as (_, policy, seq, receipt, _, pending):
        owner = _connect(host, trust, escrow, policy, receipt)
    # The installed prefix needs a deposit. A committed successor only needs confirmation.
    if pending:
        with registry._open(_paths(host), owner.identity, registry._SLOTS) as (_, _, rows):
            retry = (len(rows) == seq and registry._receipt(owner.identity, rows) == receipt
                     and pending == [(seq+1, _rebuild_intent(owner, rows))])
        if retry:
            with owner._history(write=True) as current:
                current.append(registry._rebuild_row(current))
    type(trust).resume(trust.base, owner, journals)
    return owner


def _rebuild_intent(owner, rows):
    return registry._intent(owner.identity, owner.receipt, registry._rebuild_row(rows))
