"""Offline operator intent deposits. Each keeper owns its key and SQLite file."""
from base64 import b64decode, b64encode
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha384
import json
import os
import sqlite3
from typing import Callable

from offline import channel_registry as registry
from offline.guard import verify_armor
from offline.witness import append_only, key_id
from tools.signed_evidence import sign_message

DOMAIN = "flowaxis-operator-intent-custody-v1"


AUTH_DOMAIN = "flowaxis-keeper-authorization-v1"


def authorization(identity, receipt, action, keys):
    """Independent signers must verify the receipt and ordered public keys first."""
    return json.dumps([identity, receipt, action, list(map(key_id, keys))], separators=(",", ":")).encode()


def authority_event(prefix, public, approval, acceptance):
    key_id(public)
    return prefix + ":".join((public.split()[1], b64encode(approval).decode(),
                              b64encode(acceptance).decode()))


def renewal_event(slot, public, acceptance):
    if type(slot) is not int or slot not in (0, 1):
        raise ValueError("expected keeper slot")
    key_id(public)
    return registry._RENEWALS[slot] + public.split()[1] + ":" + b64encode(acceptance).decode()


def _statement(identity, rows):
    previous = registry._receipt(identity, rows[:-1])
    intent = registry._intent(identity, previous, rows[-1])
    fields = (identity, previous, rows[-1], intent, registry._receipt(identity, rows))
    return json.dumps(fields, separators=(",", ":")).encode()


def _extend(identity, rows, data):
    owner, _, row, _, _ = json.loads(data)
    if owner != identity or len(row) != 4 or type(row[0]) is not int or row[0] != len(rows)+1:
        raise ValueError("wrong intent identity or sequence")
    rows.append(tuple(row))
    if len(rows) == 1:
        registry.channel._hex(identity, 64)
        registry.channel._hex(row[2], 96)
        registry.channel._hex(row[3], 96)
    else:
        registry._validate_successor(rows)
    if data != _statement(identity, rows):
        raise ValueError("invalid intent chain")


def provision(path, identity, enrollment):
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE scope(id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, policy TEXT)")
        db.execute("INSERT INTO scope VALUES(1,?,?)", (identity, enrollment))
        db.execute("CREATE TABLE deposits(seq INTEGER PRIMARY KEY, data BLOB NOT NULL, signature BLOB NOT NULL)")
        append_only(db, "scope", "id")
        append_only(db, "deposits", "seq")


def _connect(path, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing keeper journal")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)


def read(path):
    with closing(_connect(path, "ro")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return db.execute("SELECT data,signature FROM deposits ORDER BY seq").fetchall()


def deposit(path, private_key, data):
    """Return only after commit. An exact retry may recover a lost acknowledgement."""
    with closing(_connect(path, "rw")) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        identity, policy = db.execute("SELECT owner,policy FROM scope WHERE id=1").fetchone()
        rows = []
        for seq, stored, signature in db.execute("SELECT * FROM deposits ORDER BY seq"):
            if seq != len(rows)+1:
                raise ValueError("broken keeper sequence")
            _extend(identity, rows, stored)
        if rows and rows[0][1] != policy:
            raise ValueError("wrong keeper policy")
        if rows and data == stored:
            return signature
        _extend(identity, rows, data)
        if rows[0][1] != policy:
            raise ValueError("wrong keeper policy")
        signature = sign_message(data, private_key, DOMAIN)
        db.execute("INSERT INTO deposits VALUES (?,?,?)", (len(rows), data, signature))
    return signature


@dataclass(frozen=True)
class Escrow:
    keys: tuple
    submit: Callable
    reserves: tuple = ()
    authority: str | None = None

    @property
    def enrollment(self):
        ids = tuple(map(key_id, self.keys))
        if len(ids) != 2 or len(set(ids)) != 2:
            raise ValueError("two distinct intent keepers required")
        if self.reserves:
            ids += tuple(map(key_id, self.reserves))
            if len(ids) != 4 or len(set(ids)) != 4:
                raise ValueError("two distinct unused reserves required")
            if self.authority is not None:
                approver = key_id(self.authority)
                if approver in ids:
                    raise ValueError("independent recovery authority required")
                return "escrow-v3/" + "/".join((*ids, approver))
            return "escrow-v2/" + "/".join(ids)
        if self.authority is not None:
            raise ValueError("two reserves required")
        return "escrow-v1/" + "/".join(ids)

    def active(self, rows):
        return self._roles(rows)[0]

    def _roles(self, rows):
        if rows[0][1] != self.enrollment:
            raise ValueError("wrong intent keepers")
        authority, nominee = self.authority, None
        joint = False
        active = list(self.keys)
        reserves = list(self.reserves)
        used = set(self.enrollment.split("/")[1:])
        for _, event, _, _ in rows[1:]:
            if not registry._keeper_event(event):
                continue
            if not reserves or (event not in registry._ACTIVATIONS and self.authority is None):
                raise ValueError("unsupported keeper change")
            if event.startswith(registry._AUTHORIZE_JOINT):
                if nominee is None or None in reserves:
                    raise ValueError("nominee and both standbys required")
                joint = True
                continue
            if event.startswith(registry._JOINT):
                if not joint or nominee is None or None in reserves:
                    raise ValueError("no current joint authorization")
                authority, nominee = nominee, None
                active, reserves = reserves, [None, None]
                joint = False
                continue
            # Every other role transition invalidates the approved combination.
            joint = False
            if event.startswith(registry._EMERGENCY):
                if nominee is None:
                    raise ValueError("no preauthorized authority")
                authority, nominee = nominee, None
                continue
            if event.startswith((registry._NOMINATE, registry._ROTATE)):
                blob, _, _ = event.split("/", 1)[1].split(":")
                candidate = "ssh-ed25519 " + blob
                fingerprint = key_id(candidate)
                if blob != candidate.split()[1] or fingerprint in used:
                    raise ValueError("fresh authority required")
                used.add(fingerprint)
                if event.startswith(registry._NOMINATE):
                    nominee = candidate
                else:
                    authority, nominee = candidate, None
                continue
            if event.startswith(registry._RENEWALS):
                slot = int(event.startswith(registry._RENEWALS[1]))
                blob, _ = event.split("/", 1)[1].split(":", 1)
                public = "ssh-ed25519 " + blob
                fingerprint = key_id(public)
                if blob != public.split()[1]:
                    raise ValueError("noncanonical standby")
                if reserves[slot] is not None or fingerprint in used:
                    raise ValueError("spent slot and fresh reserve required")
                used.add(fingerprint)
                reserves[slot] = public
                continue
            slots = (0, 1) if event.startswith(registry._DUAL) else (registry._ACTIVATIONS.index(event),)
            for slot in slots:
                if reserves[slot] is None:
                    raise ValueError("missing standby")
                active[slot], reserves[slot] = reserves[slot], None
        return tuple(active), authority, nominee, tuple(reserves)

    def signers(self, identity, rows):
        # The preceding rows are pinned by the receipt or verified one by one during replay.
        keys, authority, nominee, reserves = self._roles(rows)
        event = rows[-1][1]
        if event.startswith((registry._AUTHORIZE_JOINT, registry._JOINT)):
            action, payload = event.split("/", 1)
            if event.startswith(registry._AUTHORIZE_JOINT):
                approval, encoded = payload.split(":")
                public = nominee
                targets = (authority, nominee, *reserves)
                message = authorization(identity, registry._receipt(identity, rows[:-1]), action, targets)
                verify_armor(message, b64decode(approval, validate=True), authority, AUTH_DOMAIN)
            else:
                public, encoded = authority, payload
                targets = (self._roles(rows[:-1])[1], authority, *keys)
        elif event.startswith(registry._AUTHORITY):
            previous = self._roles(rows[:-1])[1]
            action, payload = event.split("/", 1)
            if event.startswith(registry._EMERGENCY):
                public, encoded = authority, payload
            else:
                blob, approval, encoded = payload.split(":")
                public = "ssh-ed25519 " + blob
                message = authorization(identity, registry._receipt(identity, rows[:-1]),
                                        action, (previous, public))
                verify_armor(message, b64decode(approval, validate=True), previous, AUTH_DOMAIN)
            targets = (previous, public)
        elif event.startswith(registry._DUAL):
            public = authority
            action, targets = "recover-both", keys
            encoded = event[len(registry._DUAL):]
        elif event.startswith(registry._RENEWALS):
            slot = int(event.startswith(registry._RENEWALS[1]))
            blob, encoded = event.split("/", 1)[1].split(":", 1)
            public = "ssh-ed25519 " + blob
            action, targets = "renew-" + str(slot), (public,)
        else:
            return keys
        receipt = registry._receipt(identity, rows[:-1])
        verify_armor(authorization(identity, receipt, action, targets),
                     b64decode(encoded, validate=True), public, AUTH_DOMAIN)
        return keys

    def verify(self, identity, rows, proofs):
        expected = _statement(identity, rows)
        for key, (data, signature) in zip(self.signers(identity, rows), proofs, strict=True):
            if data != expected:
                raise ValueError("wrong retained intent")
            verify_armor(data, signature, key, DOMAIN)

    def retain(self, identity, rows):
        data = _statement(identity, rows)
        self.verify(identity, rows, ((data, self.submit(i, data)) for i in range(2)))

    def reconstruct(self, identity, receipt, journals):
        if len(journals) != 2:
            raise ValueError("both keeper histories required")
        rows = []
        for pair in zip(*journals, strict=True):
            _extend(identity, rows, pair[0][0])
            self.verify(identity, rows, pair)
        if not rows or registry._receipt(identity, rows) != receipt:
            raise ValueError("keeper histories do not match committed receipt")
        return rows

    def restore_keeper(self, path, slot, identity, receipt, journals):
        """Import the exact archived signatures. No old private key is required."""
        if type(slot) is not int or slot not in (0, 1):
            raise ValueError("expected keeper slot")
        exports = tuple(tuple(j) for j in journals)
        self.reconstruct(identity, receipt, exports)
        provision(path, identity, self.enrollment)
        with closing(_connect(path, "rw")) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.executemany("INSERT INTO deposits VALUES (?,?,?)",
                           ((n, *record) for n, record in enumerate(exports[slot], 1)))

    def pending(self, identity, rows, journals, intent):
        n = len(rows)
        if len(journals) != 2 or any(len(j) not in (n, n+1) for j in journals):
            raise ValueError("missing or gapped keeper history")
        receipt = registry._receipt(identity, rows)
        self.reconstruct(identity, receipt, tuple(j[:n] for j in journals))
        successor = None
        for i, journal in enumerate(journals):
            if len(journal) == n:
                continue
            data, signature = journal[n]
            proposed = rows.copy()
            _extend(identity, proposed, data)
            row = proposed[-1]
            if row[1] not in ("rotate", "revoke", "recover") and not registry._keeper_event(row[1]):
                raise ValueError("retry the original external operation")
            if registry._intent(identity, receipt, row) != intent:
                raise ValueError("unexpected pending intent")
            verify_armor(data, signature, self.signers(identity, proposed)[i], DOMAIN)
            successor = row
        if successor is None:
            raise ValueError("no pending deposit")
        return successor

    def archive_exports(self, path, identity, receipt, journals):
        """Write once outside both keeper stores. Pin the returned digest separately."""
        pair = tuple(tuple((bytes(data), bytes(sig)) for data, sig in journal) for journal in journals)
        self.reconstruct(identity, receipt, pair)
        payload = json.dumps([[(data.hex(), sig.hex()) for data, sig in journal]
                              for journal in pair], separators=(",", ":")).encode()
        return self._write_archive(path, payload)

    @staticmethod
    def _write_archive(path, payload):
        with path.open("xb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        return sha384(payload).hexdigest()

    def recover_exports(self, path, identity, receipt, digest):
        """Recover both original signed exports without any keeper private key."""
        if path.is_symlink() or not path.is_file():
            raise ValueError("missing export archive")
        payload = path.read_bytes()
        if sha384(payload).hexdigest() != digest:
            raise ValueError("unexpected export archive")
        return self._decode_exports(payload, identity, receipt)

    def _decode_exports(self, payload, identity, receipt):
        pair = tuple([(bytes.fromhex(data), bytes.fromhex(sig)) for data, sig in journal]
                     for journal in json.loads(payload))
        self.reconstruct(identity, receipt, pair)
        return pair

    def recover_replicas(self, paths, identity, receipt, digest):
        """Return one verified pair and the indexes needing replacement. Never vote."""
        paths = tuple(paths)
        if len(paths) < 2 or len({p.parent.resolve() for p in paths}) != len(paths):
            raise ValueError("separate archive directories required")
        pair, failed, seen = None, [], set()
        for index, path in enumerate(paths):
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("missing archive")
                with path.open("rb") as source:
                    stat = os.fstat(source.fileno())
                    file_id = (stat.st_dev, stat.st_ino)
                    payload = source.read()
                if file_id in seen or sha384(payload).hexdigest() != digest:
                    raise ValueError("duplicate or invalid archive")
            except (OSError, ValueError):
                failed.append(index)
                continue
            seen.add(file_id)
            if pair is None:
                pair = self._decode_exports(payload, identity, receipt)
        if pair is None:
            raise ValueError("no verified export replica")
        return pair, tuple(failed)

    def replicate_exports(self, source, target, identity, receipt, digest):
        """Copy a pinned archive to a fresh location and verify readback."""
        if source.parent.resolve() == target.parent.resolve():
            raise ValueError("separate archive directories required")
        if source.is_symlink() or not source.is_file():
            raise ValueError("missing source archive")
        payload = source.read_bytes()
        if sha384(payload).hexdigest() != digest:
            raise ValueError("unexpected source archive")
        self._decode_exports(payload, identity, receipt)
        self._write_archive(target, payload)
        self.recover_exports(target, identity, receipt, digest)
