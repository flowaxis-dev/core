"""Read-only history of an already closed observation. No clock grants or releases."""
from base64 import b64decode, b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
import time

from offline.escrow import Final, _agree
from offline.guard import verify_armor
from offline.ocsp import verify_status
from offline.timestamp import _verify_at
from offline.witness import key_id
from tools.signed_evidence import sign_message

DOMAIN = "flowaxis-offline-history-v1"


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate field")
    return result


def _encode(data):
    return b64encode(data).decode("ascii")


def _decode(value):
    return b64decode(value, validate=True)


def pack(policy, query, response, copies, *, crl, ocsp, responder=None):
    """Capture the original policy bytes, challenge, timestamp and signed copies."""
    rows = [[name, json.loads(record.message()), _encode(stamp), _encode(signature)]
            for name, record, stamp, signature in copies]
    if not crl:
        raise ValueError("new archives require a CRL")
    request, reply = ocsp
    if not request or not reply:
        raise ValueError("new archives require OCSP")
    return json.dumps([_encode(policy), _encode(query), _encode(response), rows, _encode(crl),
                       _encode(request), _encode(reply)] + ([] if responder is None else [_encode(responder)]),
                      separators=(",", ":"), sort_keys=True).encode("ascii")


@dataclass(frozen=True)
class History:
    identity: str
    tip: str
    evidence_sha256: str
    policy_sha256: str
    sealed: int
    checked: int
    revocation_evidence: str = "unavailable"
    ocsp_sha256: str = "unavailable"


def _verify(data, identity, policy_pin, observed, reviewers, revoked=frozenset()):
    if type(data) is not bytes or not 0 < len(data) <= 512 * 1024:
        raise ValueError("invalid evidence size")
    fields = json.loads(data, object_pairs_hook=_unique)
    if not isinstance(fields, list) or len(fields) not in (4, 5, 7, 8):
        raise ValueError("unknown archive format")
    raw, query, response, rows = fields[:4]
    crl = _decode(fields[4]) if len(fields) >= 5 else None
    if observed is None and crl is None:
        raise ValueError("cannot attest legacy archive without CRL")
    if observed is None and len(fields) < 7:
        raise ValueError("cannot attest legacy archive without OCSP")
    policy_bytes = _decode(raw)
    if sha256(policy_bytes).hexdigest() != policy_pin:
        raise ValueError("untrusted policy")
    policy = json.loads(policy_bytes, object_pairs_hook=_unique)
    custodians = policy["custodians"]
    custody_ids = {key_id(key) for key in custodians.values()}
    if custody_ids.intersection(revoked):
        raise ValueError("revoked custody key")
    if reviewers.intersection(custody_ids):
        raise ValueError("reviewer also holds a custody key")
    root = policy["root"].encode("ascii")
    query = _decode(query)
    if sha256(query).hexdigest() != policy["query"]:
        raise ValueError("unexpected time challenge")
    copies = [(name, Final(**fields), _decode(token), _decode(signature))
              for name, fields, token, signature in rows]
    record, token = _agree(identity, copies, custodians)
    utc = _verify_at(("flowaxis-offline-clock-v2/" + identity).encode(), _decode(response),
                     root, observed=observed, query=query, crl=crl)
    sealed = _verify_at(record.message(), token, root, observed=observed, crl=crl)
    if (utc != policy["utc"] or sealed != policy["sealed"] or sealed < record.floor
            or utc > sealed or sealed > (observed if observed is not None else int(time.time()))):
        raise ValueError("inconsistent evidence chronology")
    ocsp_hash = "unavailable"
    if len(fields) >= 7:
        request, reply = map(_decode, fields[5:7])
        verify_status(root, (_decode(response), token), request, reply, observed=observed,
                      responder=_decode(fields[7]) if len(fields) == 8 else None, crl=crl)
        ocsp_hash = sha256(reply).hexdigest()
    status = sha256(crl).hexdigest() if crl is not None else "unavailable"
    return record, sealed, status, ocsp_hash


def _statement(data, identity, policy_pin, observed):
    return json.dumps([identity, policy_pin, sha256(data).hexdigest(), observed],
                      separators=(",", ":")).encode("ascii")


def attest(data, identity, policy_pin, private_key):
    """Only current verification can create a dated statement."""
    observed = int(time.time())
    _verify(data, identity, policy_pin, None, set())
    _verify(data, identity, policy_pin, observed, set())
    return observed, sign_message(_statement(data, identity, policy_pin, observed), private_key, DOMAIN)


def inspect_history(data, approvals, *, identity, policy_pin, evidence_pin, reviewers, revoked):
    """Use externally pinned trust and evidence. Never use an archive-provided key or time."""
    if type(data) is not bytes or sha256(data).hexdigest() != evidence_pin:
        raise ValueError("unexpected evidence")
    keys = {key_id(key) for key in reviewers.values()}
    if len(reviewers) != 3 or len(keys) != 3:
        raise ValueError("three separate reviewers required")
    times = {}
    for name, observed, signature in approvals:
        if (name not in reviewers or name in times or key_id(reviewers[name]) in revoked
                or type(observed) is not int or not 0 < observed <= int(time.time())):
            raise ValueError("invalid or revoked reviewer")
        verify_armor(_statement(data, identity, policy_pin, observed), signature, reviewers[name], DOMAIN)
        times[name] = observed
    if len(times) < 2:
        raise ValueError("missing historical attestations")
    for observed in sorted(set(times.values())):
        record, sealed, status, ocsp_hash = _verify(data, identity, policy_pin, observed, keys, revoked)
    return History(identity, record.tip, evidence_pin, policy_pin, sealed, max(times.values()), status, ocsp_hash)

def load_trust(raw, *, expected_pin, identity):
    """Authenticate the entire separate review policy before reading any keys."""
    if type(raw) is not bytes or len(raw) > 16384 or sha256(raw).hexdigest() != expected_pin:
        raise ValueError("untrusted review policy")
    fields = json.loads(raw, object_pairs_hook=_unique)
    required = {"identity", "policy_pin", "evidence_pin", "reviewers", "revoked"}
    if set(fields) != required or fields["identity"] != identity:
        raise ValueError("unexpected policy scope")
    if type(fields["revoked"]) is not list or type(fields["reviewers"]) is not dict:
        raise ValueError("invalid review policy")
    fields["revoked"] = frozenset(fields["revoked"])
    return fields
