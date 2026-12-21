"""Offline witness worker. The supervisor supplies all paths and the time authority."""
from base64 import b64decode
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import time

from offline.retention import DOMAIN, Ticket
from offline.witness import Witness
from tools.signed_evidence import verify_message

CLOCK_DOMAIN = "flowaxis-offline-clock-v1"
LEASE = 300
SKEW = 5


def verify_armor(message, signature, public, domain):
    # Windows OpenSSH emits CRLF armor. The signed message stays byte-exact.
    verify_message(message, signature.replace(b"\r\n", b"\n"), public, domain)


class Clock:
    def __init__(self, identity):
        self.challenge = identity + "/" + secrets.token_hex(32)
        self.start = time.monotonic()
        self.epoch = None

    def authorize(self, epoch, signature, public):
        if self.epoch is not None or type(epoch) is not int or epoch <= 0:
            raise ValueError("invalid time grant")
        verify_armor(f"{self.challenge}/{epoch}".encode(), signature, public, CLOCK_DOMAIN)
        if not 0 <= time.monotonic() - self.start <= 30:
            raise ValueError("late time grant")
        self.start = time.monotonic()
        self.epoch = epoch
        self.now()

    def now(self):
        elapsed = time.monotonic() - self.start
        if self.epoch is None or not 0 <= elapsed < LEASE:
            raise ValueError("missing or expired time grant")
        current = self.epoch + int(elapsed)
        if not abs(time.time() - current) <= SKEW:
            raise ValueError("clock drift")
        return current


def state(db):
    digest = sha256()
    for table in ("identity", "keys", "revoked", "records", "spent"):
        digest.update(table.encode())
        for row in db.execute(f"SELECT * FROM {table} ORDER BY 1"):
            digest.update(json.dumps(row, separators=(",", ":")).encode())
    return digest.hexdigest()


def bootstrap(witness, checkpoint):
    """Operator-only enrollment of an empty witness. Never recover by re-enrollment."""
    with witness.transaction(False) as db:
        if any(db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] != expected
               for name, expected in (("keys", 1), ("revoked", 0), ("records", 0), ("spent", 0))):
            raise ValueError("expected fresh witness")
        checkpoint.touch(exist_ok=False)
        with closing(sqlite3.connect(checkpoint)) as anchor, anchor:
            anchor.execute("CREATE TABLE head(id TEXT PRIMARY KEY, digest TEXT, floor INTEGER)")
            anchor.execute("INSERT INTO head VALUES (?,?,?)", (witness.identity, state(db), 0))


@dataclass(frozen=True)
class Guard(Witness):
    checkpoint: Path | None
    clock: Clock

    @contextmanager
    def transaction(self, write):
        if self.checkpoint.is_symlink() or not self.checkpoint.is_file():
            raise ValueError("missing checkpoint")
        uri = self.checkpoint.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True)) as anchor, anchor:
            anchor.execute("BEGIN IMMEDIATE")
            head = anchor.execute("SELECT digest,floor FROM head WHERE id=?", (self.identity,)).fetchone()
            with super().transaction(write) as db:
                now = self.clock.now()
                if not head or head[0] != state(db) or head[1] > now:
                    raise ValueError("stale witness or clock")
                yield db
                end = self.clock.now()
                if end < now:
                    raise ValueError("clock moved backwards")
                anchor.execute("UPDATE head SET digest=?,floor=? WHERE id=?", (state(db), end, self.identity))
                # A crash after this commit blocks the older witness. Never acknowledge it.
                anchor.commit()

    def request(self, request):
        # Persist observed time even if the following operation is denied (e.g. expiry).
        with self.transaction(False):
            pass
        if set(request) != {"ticket", "public", "signature", "register", "claim", "local"}:
            raise ValueError("invalid request")
        ticket = Ticket(**request["ticket"])
        public = request["public"]
        signature = b64decode(request["signature"], validate=True)
        verify_armor(ticket.message(), signature, public, DOMAIN)
        register = request["register"]
        claim, local = request["claim"], request["local"]
        if type(register) is not bool or (register and (claim is not None or local is not None)):
            raise ValueError("invalid operation")
        for pair in (claim, local):
            if pair is not None and (type(pair) is not list or len(pair) != 2
                                     or any(type(n) is not int or n <= 0 for n in pair)):
                raise ValueError("invalid observation")
        with self.observe(ticket, public, register=register, claim=claim,
                          local=tuple(local) if local is not None else None):
            now = self.clock.now()
            if not ticket.issued <= now < ticket.retain_until:
                raise ValueError("outside retention")
            if claim is not None and (claim[0] == ticket.run or abs(claim[1]-now) > SKEW
                                      or not ticket.issued <= claim[1] < ticket.issued + 86400
                                      or now >= ticket.issued + 86400):
                raise ValueError("invalid claim time or receiver")


class DelegatedGuard(Guard):
    """Only the supervisor has access to the journal. One outstanding exchange."""
    @contextmanager
    def transaction(self, write):
        with Witness.transaction(self, write) as db:
            before = state(db)
            start = self.clock.now()
            yield db
            end = self.clock.now()
            if end < start:
                raise ValueError("clock moved backwards")
            request = [self.identity, before, state(db), end]
            print("checkpoint " + json.dumps(request), flush=True)
            if sys.stdin.readline(32).strip() != "committed" or self.clock.now() < end:
                raise ValueError("checkpoint unavailable")


def serve():
    _, path, identity, checkpoint, public_file = sys.argv
    clock = Clock(identity)
    print(clock.challenge, flush=True)
    grant = json.loads(sys.stdin.readline(8192))
    clock.authorize(grant["epoch"], b64decode(grant["signature"], validate=True),
                    Path(public_file).read_text(encoding="ascii"))
    guard = (DelegatedGuard(Path(path), identity, None, clock) if checkpoint == "-"
             else Guard(Path(path), identity, Path(checkpoint), clock))
    print("ready", flush=True)
    while line := sys.stdin.readline(16385):
        if len(line) > 16384 or not line.endswith("\n"):
            raise ValueError("invalid frame")
        try:
            guard.request(json.loads(line))
        except (ValueError, TypeError, sqlite3.Error, KeyError):
            print("denied", flush=True)
        else:
            print("accepted", flush=True)


if __name__ == "__main__":
    serve()
