"""Bind the witnessed ZIP archive to two independently observed Core PR runs."""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import re

from offline.retention import Ticket, WEEK, recover
from tools.custody import inspect_payload
from tools.provenance import MATRIX, fingerprint, verify_run

REPO = 1500091493
PROFILE = "aws-lambda"
DAY = 86400


@dataclass(frozen=True)
class Candidate:
    # Supply from a reviewed PR snapshot and Git, never from the downloaded ZIP.
    run: int
    head: str
    revision: str
    tree: str
    fixture_tree: str
    config: str
    locks: str

    def verify(self, record, api, digest, now, *, hosted=False):
        expected = dict(repository_id=REPO, event="pull_request", head=self.head, tree=self.tree,
                        revision=self.revision, caller=self.revision, core=self.revision,
                        run=self.run, attempt=1, profile="examples/" + PROFILE, kind="zip",
                        subject="zip", arch="arm64", sha256=digest, matrix=fingerprint(MATRIX),
                        config=self.config, locks=self.locks)
        verify_run(record, api, workflow=".github/workflows/check.yml", expected=expected)
        created = datetime.fromisoformat(api["created_at"].replace("Z", "+00:00"))
        if (created.tzinfo is None or not 0 <= now - created.timestamp() < (WEEK if hosted else DAY)
                or api["head_repository"]["id"] != REPO or self.head == self.revision
                or not all(re.fullmatch("[0-9a-f]{40}", ref)
                           for ref in (self.head, self.revision, self.tree, self.fixture_tree))
                or type(self.run) is not int or self.run <= 0):
            raise ValueError("invalid or stale Lambda candidate")
        return created.timestamp()

    def ticket(self, record, api, payload, now):
        digest = sha256(payload).hexdigest()
        self.verify(record, api, digest, now)
        inspect_payload(payload, {"kind": "zip", "language": "go", "arch": "arm64"})
        return Ticket(REPO, self.run, 1, self.head, self.revision, self.revision,
                      PROFILE, digest, now, now + WEEK)


def receive(path, ticket, producer, consumer, record, api, *, now, authority, witness):
    """Only release the retained bytes after the later job and both ledgers agree."""
    expected = Ticket(REPO, producer.run, 1, producer.head, producer.revision, producer.revision,
                      PROFILE, ticket.digest, ticket.issued, ticket.issued + WEEK)
    if (ticket != expected or producer.run == consumer.run
            or producer.fixture_tree != consumer.fixture_tree
            or producer.config != consumer.config or producer.locks != consumer.locks):
        raise ValueError("incompatible Go handoff")
    created = consumer.verify(record, api, ticket.digest, now)
    if created < ticket.issued:
        raise ValueError("receiver predates retention")
    return recover(path, ticket, receiver=consumer.run, now=now, authority=authority, witness=witness)
