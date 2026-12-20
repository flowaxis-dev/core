"""Operator-owned channel history. The custodian receives read-only access."""
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from hashlib import sha384
import json
from pathlib import Path
from typing import Callable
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


_REPLACEMENTS = ("replace-east", "replace-west", "rebuild-set")


_ACTIVATIONS = ("activate-keeper-0", "activate-keeper-1")


_RENEWALS = ("renew-keeper-0/", "renew-keeper-1/")
_DUAL = "recover-keepers/"
_NOMINATE = "nominate-authority/"
_ROTATE = "rotate-authority/"
_EMERGENCY = "recover-authority/"
_AUTHORIZE_JOINT = "authorize-joint/"
_JOINT = "recover-joint/"
_AUTHORITY = (_NOMINATE, _ROTATE, _EMERGENCY, _AUTHORIZE_JOINT, _JOINT)


def _keeper_event(event):
    return event in _ACTIVATIONS or event.startswith(_RENEWALS + _AUTHORITY + (_DUAL,))


def _revoked(rows):
    for _, event, _, _ in reversed(rows):
        if event.startswith((_DUAL, _EMERGENCY, _JOINT)):
            return True
        if event not in _REPLACEMENTS and not _keeper_event(event):
            return event == "revoke"
    raise ValueError("missing enrollment")


def _intent(identity, previous, row):
    data = json.dumps(["flowaxis-operator-intent-v1", identity, previous, row], separators=(",", ":"))
    return sha384(data.encode()).hexdigest()


def _successor_receipt(identity, previous, rows):
    if len(rows) < 2 or _receipt(identity, rows[:-1]) != previous:
        raise ValueError("expected immediate predecessor receipt")
    _validate_successor(rows)
    return _receipt(identity, rows)


def _rebuild_row(rows):
    return (len(rows)+1, "rebuild-set", *rows[-1][2:])


def _validate_successor(rows):
    # The surviving receipt authenticates the prefix. Check the one unpinned event.
    seq, event, fingerprint, pin = rows[-1]
    _, _, key, previous = rows[-2]
    channel._hex(fingerprint, 96)
    channel._hex(pin, 96)
    if event in ("rotate", "recover"):
        valid = pin == previous and all(row[2] != fingerprint for row in rows[:-1])
    elif _keeper_event(event) and rows[0][1].startswith("escrow-v3/"):
        valid = pin == previous and fingerprint == key
    elif event in _ACTIVATIONS:
        valid = (rows[0][1].startswith("escrow-v2/") and pin == previous and fingerprint == key
                 and all(row[1] != event for row in rows[:-1]))
    elif event == "revoke" or event in _REPLACEMENTS:
        valid = pin == previous and fingerprint == key
    else:
        valid = (event in ("prepare", "confirm") and fingerprint == key
                 and all(row[3] != pin for row in rows[:-1]))
    if event not in _REPLACEMENTS and not _keeper_event(event) and _revoked(rows[:-1]) != (event == "recover"):
        valid = False
    if not valid or seq != len(rows):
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
def _open(paths, identity, slots, write=False, *, replacing=None):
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
            if replacing is not None and slot == replacing:
                if not write or rows or not history:
                    raise ValueError("empty replacement slot required")
                # Copy and activate under one transaction. A crash cannot expose a usable prefix.
                db.executemany(f"INSERT INTO {schema}.history VALUES (?,?,?,?)", history)
                continue
            if history is not None and rows != history:
                raise ValueError("registry mirrors diverge")
            history = rows
        yield db, schemas, history


def _append(db, schemas, row):
    for schema in schemas:
        db.execute(f"INSERT INTO {schema}.history VALUES (?,?,?,?)", row)


def _copy_history(path, identity, slot, rows):
    _initialize(path, identity, slot)
    with _open((path,), identity, (slot,), write=True) as (db, schemas, _):
        for row in rows:
            _append(db, schemas, row)


_SLOTS = ("operator", "east", "west")


@dataclass
class Registry:
    path: Path
    identity: str
    receipt: str
    mirrors: tuple = ()
    retain_intent: Callable | None = None
    escrow: object = None
    export_trust: object = None

    def _policy(self, rows):
        if rows[0][1] == "enroll" and self.escrow is None:
            return
        from offline.intent_custody import Escrow
        if not isinstance(self.escrow, Escrow) or rows[0][1] != self.escrow.enrollment:
            raise ValueError("pinned intent keepers required")

    @classmethod
    def provision(cls, path, identity, key, checkpoint, *, mirrors=(), escrow=None):
        channel._hex(identity, 64)
        if escrow is not None and not mirrors:
            raise ValueError("escrow requires both mirrors")
        event = "enroll" if escrow is None else escrow.enrollment
        row = (1, event, _fingerprint(key), channel._hex(checkpoint, 96))
        owner = cls(path, identity, _receipt(identity, [row]), tuple(mirrors), escrow=escrow)
        owner._policy([row])
        paths = _paths(path, mirrors)
        slots = _SLOTS if mirrors else (None,)
        if any(p.exists() for p in paths):
            raise FileExistsError("fresh registry paths required")
        for target, slot in zip(paths, slots, strict=True):
            _initialize(target, identity, slot)
        with _open(paths, identity, slots, write=True) as (db, schemas, rows):
            if escrow is not None:
                escrow.retain(identity, [row])
            _append(db, schemas, row)
        return owner

    @classmethod
    def rebuild_set(cls, path, identity, receipt, *, mirrors, escrow, journals, export_trust=None):
        """Fence all old paths. Replay two complete signed journals into three fresh files."""
        if not mirrors:
            raise ValueError("both replacement mirrors required")
        paths = _paths(path, mirrors)
        from offline.intent_custody import Escrow
        if not isinstance(escrow, Escrow):
            raise ValueError("pinned intent keepers required")
        rows = escrow.reconstruct(identity, receipt, journals)
        owner = cls(path, identity, receipt, tuple(mirrors), escrow=escrow, export_trust=export_trust)
        if any(p.exists() for p in paths):
            raise FileExistsError("fresh registry paths required")
        for target, slot in zip(paths, _SLOTS, strict=True):
            _initialize(target, identity, slot)
        with _open(paths, identity, _SLOTS, write=True) as (db, schemas, _):
            rows.append(_rebuild_row(rows))
            _validate_successor(rows)
            if export_trust is not None:
                export_trust.reserve(owner, _intent(identity, receipt, rows[-1]))
            escrow.retain(identity, rows)
            for row in rows:
                _append(db, schemas, row)
        owner._committed(rows)
        return owner

    @classmethod
    def recover_receipt(cls, path, identity, previous, *, mirrors, escrow=None, proofs=None):
        """Read-only reconciliation of one lost acknowledgement, never a new enrollment."""
        if not mirrors:
            raise ValueError("both registry mirrors required")
        with _open(_paths(path, mirrors), identity, _SLOTS) as (_, _, rows):
            current = _successor_receipt(identity, previous, rows)
            owner = cls(path, identity, current, tuple(mirrors), escrow=escrow)
            owner._policy(rows)
            if escrow is not None:
                escrow.verify(identity, rows, proofs or ())
        return owner

    @classmethod
    def restore(cls, path, identity, receipt, *, mirrors, escrow=None):
        """Rebuild only the operator file from agreeing mirrors and a trusted current receipt."""
        return cls._restore(path, identity, receipt, mirrors, None, escrow)

    @classmethod
    def restore_after_loss(cls, path, identity, previous, *, mirrors, intent, escrow=None):
        """Both the primary and latest receipt are unavailable. Never infer the intent."""
        return cls._restore(path, identity, previous, mirrors, intent, escrow, lost=True)

    @classmethod
    def _restore(cls, path, identity, receipt, mirrors, intent, escrow, lost=False):
        if not mirrors:
            raise ValueError("both registry mirrors required")
        _paths(path, mirrors)
        with _open(mirrors, identity, _SLOTS[1:]) as (_, _, rows):
            if not rows:
                raise ValueError("empty registry")
            cls(path, identity, receipt, tuple(mirrors), escrow=escrow)._policy(rows)
            if lost:
                current = _successor_receipt(identity, receipt, rows)
                if escrow is not None:
                    escrow.verify(identity, rows, intent or ())
                elif _intent(identity, receipt, rows[-1]) != intent:
                    raise ValueError("wrong independent operator intent")
                receipt = current
            elif _receipt(identity, rows) != receipt:
                raise ValueError("stale or foreign registry mirrors")
            _copy_history(path, identity, "operator", rows)
        restored = cls(path, identity, receipt, tuple(mirrors), escrow=escrow)
        with restored._history():
            return restored

    def replace_mirror(self, slot, fresh_path):
        """Explicitly fence one failed slot. Never open or overwrite its previous file."""
        with getattr(self.export_trust, "session", nullcontext)():
            return self._replace_mirror(slot, fresh_path)

    def _replace_mirror(self, slot, fresh_path):
        if slot not in _SLOTS[1:] or len(self.mirrors) != 2:
            raise ValueError("specify east or west")
        index, survivor = (0, "west") if slot == "east" else (1, "east")
        targets = list(self.mirrors)
        if fresh_path.resolve() == targets[index].resolve():
            raise ValueError("fresh mirror path required")
        targets[index] = fresh_path
        _paths(self.path, targets)
        sources = (self.path, targets[1-index])
        with _open(sources, self.identity, ("operator", survivor)) as (_, _, rows):
            if not rows or _receipt(self.identity, rows) != self.receipt:
                raise ValueError("stale replacement sources")
        _initialize(fresh_path, self.identity, slot)
        replacement = Registry(self.path, self.identity, self.receipt, tuple(targets), self.retain_intent,
                               self.escrow, self.export_trust)
        with replacement._history(write=True, replacing=slot) as rows:
            rows.append((len(rows)+1, "replace-"+slot, *rows[-1][2:]))
        return replacement

    @contextmanager
    def _history(self, write=False, *, replacing=None):
        with getattr(self.export_trust, "session", nullcontext)(), self._transaction(write, replacing) as rows:
            yield rows

    @contextmanager
    def _transaction(self, write, replacing):
        paths = _paths(self.path, self.mirrors)
        slots = _SLOTS if self.mirrors else (None,)
        with _open(paths, self.identity, slots, write, replacing=replacing) as (db, schemas, rows):
            if not rows or self.receipt != _receipt(self.identity, rows):
                raise ValueError("stale or foreign channel registry")
            if write:
                self._policy(rows)
            count = len(rows)
            yield rows
            if write and len(rows) > count:
                _validate_successor(rows)
                intent = _intent(self.identity, self.receipt, rows[-1])
                if self.export_trust is not None:
                    self.export_trust.reserve(self, intent)
                if self.retain_intent is not None:
                    self.retain_intent(intent)
                if self.escrow is not None:
                    self.escrow.retain(self.identity, rows)
                _append(db, schemas, rows[-1])
        if write and len(rows) > count:
            self._committed(rows)

    def _committed(self, rows):
        self.receipt = _receipt(self.identity, rows)
        publish = getattr(self.export_trust, "after_commit", None)
        if publish is not None:
            publish(self)

    @staticmethod
    def _active(rows, key):
        _, _, fingerprint, checkpoint = rows[-1]
        if _revoked(rows) or (key is not None and _fingerprint(key) != fingerprint):
            raise ValueError("inactive channel key")
        return checkpoint

    def _channel_pin(self, rows, key):
        ready = getattr(self.export_trust, "ready", None)
        if ready is not None:
            ready(self)
        return self._active(rows, key)

    def checkpoint(self):
        with self._history() as rows:
            return self._channel_pin(rows, None)

    def _change(self, event, old, new):
        with self._history(write=True) as rows:
            seq, _, fingerprint, checkpoint = rows[-1]
            if event == "recover":
                if not _revoked(rows):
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

    def _keeper_change(self, event, journals):
        if self.escrow is None:
            raise ValueError("signed intent required")
        with self._history(write=True) as rows:
            self.escrow.reconstruct(self.identity, self.receipt, journals)
            rows.append((len(rows)+1, event, *rows[-1][2:]))
            self.escrow.signers(self.identity, rows)

    def activate_keeper(self, slot, journals):
        """Fence the outgoing writer and route its slot to the seeded standby first."""
        if type(slot) is not int or slot not in (0, 1):
            raise ValueError("expected keeper slot")
        self._keeper_change(_ACTIVATIONS[slot], journals)

    def renew_reserve(self, slot, public, acceptance, journals):
        from offline.intent_custody import renewal_event
        self._keeper_change(renewal_event(slot, public, acceptance), journals)

    def nominate_authority(self, public, approval, acceptance, journals):
        from offline.intent_custody import authority_event
        self._keeper_change(authority_event(_NOMINATE, public, approval, acceptance), journals)

    def rotate_authority(self, public, approval, acceptance, journals):
        from offline.intent_custody import authority_event
        self._keeper_change(authority_event(_ROTATE, public, approval, acceptance), journals)

    def recover_authority(self, acceptance, journals):
        from base64 import b64encode
        self._keeper_change(_EMERGENCY + b64encode(acceptance).decode(), journals)

    def authorize_joint(self, approval, acceptance, journals):
        from base64 import b64encode
        proofs = ":".join(b64encode(sig).decode() for sig in (approval, acceptance))
        self._keeper_change(_AUTHORIZE_JOINT + proofs, journals)

    def recover_joint(self, acceptance, journals):
        from base64 import b64encode
        self._keeper_change(_JOINT + b64encode(acceptance).decode(), journals)

    def recover_keepers(self, approval, journals):
        from base64 import b64encode
        self._keeper_change(_DUAL + b64encode(approval).decode(), journals)

    def reconcile_deposits(self, journals, intent):
        """Resume only a locally authorized change on a still-committed prefix."""
        if self.escrow is None:
            raise ValueError("signed intent required")
        with self._history(write=True) as rows:
            rows.append(self.escrow.pending(self.identity, rows, journals, intent))

    def revoke(self):
        """Trusted offline operator only. No possession of the lost key required."""
        self._change("revoke", None, None)

    def recover(self, successor):
        self._change("recover", None, successor)

    def serve(self, reader, writer, key, path):
        if any(path.resolve().parent == p.resolve().parent for p in (self.path, *self.mirrors)):
            raise ValueError("separate registry storage required")
        with self._history() as rows:
            pin = self._channel_pin(rows, key)
            channel.serve(reader, writer, key, path, self.identity, binding=self.receipt, checkpoint=pin)

    def call(self, reader, writer, key, *request):
        if request[1] != self.identity:
            raise ValueError("foreign custodian")
        with self._history(write=True) as rows:
            pin = self._channel_pin(rows, key)
            reply, successor = channel.call(reader, writer, key, pin, *request, binding=self.receipt)
            if successor != pin:
                if request[0] not in ("prepare", "confirm") or any(r[3] == successor for r in rows):
                    raise ValueError("unexpected checkpoint change")
                rows.append((len(rows)+1, request[0], rows[-1][2], successor))
        return reply
