"""Terminal observations only. Never authorize a claim or advance a journal here."""
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
import re

from offline.guard import verify_armor
from tools.signed_evidence import sign_message
from offline.timestamp import verify_stamp
from offline.witness import key_id

DOMAIN = "flowaxis-offline-final-v1"


@dataclass(frozen=True)
class Final:
    identity: str
    tip: str
    state: str
    floor: int
    count: int

    def message(self):
        if (not all(re.fullmatch("[a-f0-9]{64}", s) for s in (self.identity, self.tip, self.state))
                or any(type(n) is not int or n <= 0 for n in (self.floor, self.count))):
            raise ValueError("invalid final observation")
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()

    def statement(self, stamp):
        return self.message() + b"/" + sha256(stamp).hexdigest().encode()


def _agree(identity, copies, custodians):
    """A separate three-key policy per closed identity. Require distinct agreeing votes."""
    if len(custodians) != 3 or len({key_id(k) for k in custodians.values()}) != 3:
        raise ValueError("expected three distinct custodians")
    votes = set()
    agreed = None
    for name, record, stamp, signature in copies:
        if name not in custodians or name in votes or record.identity != identity:
            raise ValueError("unexpected custodian or scope")
        verify_armor(record.statement(stamp), signature, custodians[name], DOMAIN)
        if agreed is not None and agreed != (record, stamp):
            raise ValueError("conflicting final receipts")
        agreed = record, stamp
        votes.add(name)
    if len(votes) < 2:
        raise ValueError("insufficient independent copies")
    return agreed


def recover_final(identity, copies, *, custodians, root):
    record, stamp = _agree(identity, copies, custodians)
    if verify_stamp(record.message(), stamp, root) < record.floor:
        raise ValueError("timestamp predates final observation")
    return record


def deposit(store, expected, stamp, private_key, *, root):
    """One terminal vote per identity under an independently controlled store."""
    if verify_stamp(expected.message(), stamp, root) < expected.floor:
        raise ValueError("timestamp predates final observation")
    destination = store / (expected.identity + ".final")
    # Reserve before signing. An interrupted write needs manual reconciliation.
    with destination.open("xb") as output:
        signature = sign_message(expected.statement(stamp), private_key, DOMAIN)
        output.write(json.dumps([asdict(expected), b64encode(stamp).decode(),
                                 b64encode(signature).decode()]).encode())
        output.flush()
        os.fsync(output.fileno())
    return destination


def read_copy(name, path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100000:
        raise ValueError("invalid custody file")
    fields, stamp, signature = json.loads(path.read_bytes())
    return name, Final(**fields), b64decode(stamp, validate=True), b64decode(signature, validate=True)
