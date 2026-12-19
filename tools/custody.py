"""Offline artifact handoff. Only a trusted producer can seal a completed build."""
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile

from tools.feature import prepare
from tools.oci import manifest_bytes, unique
from tools.provenance import MATRIX, fingerprint
from tools.signed_evidence import sign_message, verify_message
from tools.validate_zip import MIB, validate_package

DOMAIN = "flowaxis-offline-origin-v1"
LIMIT = 128 * MIB
LIFETIME = 86400


@dataclass(frozen=True)
class Origin:
    repository_id: int
    revision: str
    tree: str
    executor: str
    run: int
    attempt: int
    version: str
    profile: str
    destination: str

    def binding(self, root):
        if (any(type(n) is not int or n <= 0 for n in (self.repository_id, self.run, self.attempt))
                or not all(re.fullmatch("[0-9a-f]{40}", v) for v in (self.revision, self.tree, self.executor))
                or not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", self.version)
                or self.destination not in ("hom", "prod")):
            raise ValueError("invalid origin")
        profile, = [p for p in MATRIX["profiles"] if p["example"] == self.profile]
        source = prepare(root, "feature/offline-custody")
        if any(profile[k] != source[k] for k in ("kind", "arch", "language", "engine", "service")):
            raise ValueError("unsupported profile")
        return dict(origin=asdict(self), matrix=fingerprint(MATRIX), config=source["config"],
                    locks=fingerprint(source["locks"]), profile=profile)


def inspect_payload(payload, profile):
    # Inspect the exact frozen bytes, never a second read of a mutable build path.
    if not 0 < len(payload) <= LIMIT:
        raise ValueError("invalid payload length")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "artifact"
        path.write_bytes(payload)
        if profile["kind"] == "oci":
            return sha256(manifest_bytes(path, profile["arch"])).hexdigest()
        config = {"runtime": {"language": profile["language"]}, "build": {"env": {"GOARCH": profile["arch"]}}}
        return validate_package(path, config)


def seal(store, origin, root, artifact, *, build_digest, private_key, now):
    """Sign before handoff. Publish one complete envelope per source run and profile."""
    binding = origin.binding(root)
    if type(now) is not int or now <= 0 or artifact.is_symlink() or not artifact.is_file():
        raise ValueError("invalid build output or time")
    with artifact.open("rb") as source:
        payload = source.read(LIMIT + 1)
    if sha256(payload).hexdigest() != build_digest:
        raise ValueError("artifact changed before signing")
    subject = inspect_payload(payload, binding["profile"])
    record = dict(binding=binding, issued=now, expires=now + LIFETIME, subject=subject,
                  sha256=sha256(payload).hexdigest(), size=len(payload))
    message = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")
    signature = sign_message(message, private_key, DOMAIN)
    slot = fingerprint([origin.repository_id, origin.run, origin.attempt, origin.profile])
    path = store / (slot + ".bundle")
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        staged = Path(tmp) / "sealed"
        with staged.open("xb") as out:
            with zipfile.ZipFile(out, "w") as archive:
                archive.writestr("origin.json", message)
                archive.writestr("origin.sig", signature)
                archive.writestr("artifact", payload)
            out.flush()
            os.fsync(out.fileno())
        # Windows rename refuses existing destinations. POSIX rename replaces them.
        if os.name == "nt":
            staged.rename(path)
        else:
            os.link(staged, path)
    return path, sha256(message).hexdigest()


def inspect_bundle(path, origin, root, *, trusted_key, receipt, now):
    """Use a pinned producer key and independently supplied build expectations."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT + 65536:
        raise ValueError("invalid envelope")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if ([e.orig_filename for e in entries] != ["origin.json", "origin.sig", "artifact"]
                or any(e.compress_type != zipfile.ZIP_STORED or e.flag_bits & 1
                       or not 0 < e.file_size <= limit or e.file_size != e.compress_size
                       for e, limit in zip(entries, (16384, 4096, LIMIT)))):
            raise ValueError("unexpected envelope layout")
        message = archive.read(entries[0])
        if sha256(message).hexdigest() != receipt:
            raise ValueError("wrong receipt")
        verify_message(message, archive.read(entries[1]), trusted_key, DOMAIN)
        record = json.loads(message, object_pairs_hook=unique)
        if (type(now) is not int or type(record["issued"]) is not int
                or not 0 < record["issued"] <= now < record["expires"]
                or record["expires"] != record["issued"] + LIFETIME
                or fingerprint(record["binding"]) != fingerprint(origin.binding(root))):
            raise ValueError("expired or mismatched origin")
        payload = archive.read(entries[2])
    if (record["size"] != len(payload) or sha256(payload).hexdigest() != record["sha256"]
            or inspect_payload(payload, record["binding"]["profile"]) != record["subject"]):
        raise ValueError("artifact substitution")
    return record, payload


def claim(path, origin, root, *, ledger, consumer_run, **policy):
    """Consume before returning bytes. Ambiguous downstream results need reconciliation."""
    if not isinstance(ledger, Path) or ledger.name == ":memory:" or ledger.is_symlink():
        raise ValueError("expected a persistent local ledger")
    if type(consumer_run) is not int or consumer_run <= 0 or consumer_run == origin.run:
        raise ValueError("expected an independent consumer run")
    record, payload = inspect_bundle(path, origin, root, **policy)
    try:
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS custody "
                       "(repo INTEGER, producer INTEGER, profile TEXT, consumer INTEGER, receipt TEXT UNIQUE, "
                       "PRIMARY KEY(repo, producer, profile))")
            db.execute("INSERT INTO custody VALUES (?, ?, ?, ?, ?)",
                       (origin.repository_id, origin.run, origin.profile, consumer_run, policy["receipt"]))
    except sqlite3.IntegrityError as exc:
        raise ValueError("replayed artifact") from exc
    return record, payload
