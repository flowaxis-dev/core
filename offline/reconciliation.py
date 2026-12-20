"""Read-only comparison of separately retained CI custody statements."""
from dataclasses import dataclass
import json

from offline.archive import _decode
from offline.guard import verify_armor
from offline.references import ROLES, Succession, inspect_references, receipt
from offline.witness import key_id

DOMAIN = "flowaxis-ci-custody-deposit-v1"
SEATS = ("operator", *ROLES)


@dataclass(frozen=True)
class FrozenHistory:
    identity: str
    version: int
    checkpoint: str
    archive_head: str
    deposit: str
    unavailable: tuple[tuple[str, str], ...]


def deposit(data, approvals, *, keepers, trust, policy_head, operator, custody, expected_receipt,
            roots, seals, records):
    """Replay a complete witnessed history before either keeper signs its own copy."""
    if custody is None or not isinstance(custody.checkpoints, tuple):
        raise ValueError("witnessed history required")
    archive = inspect_references(data, approvals, trust=trust, policy_head=policy_head,
                                 operator=operator, custody=custody, expected_receipt=expected_receipt,
                                 roots=roots, seals=seals, records=records)
    initial = [key_id(k) for k in (operator, custody.witness, *custody.guardians)]
    active = initial.copy()
    policy = json.loads(_decode(json.loads(data)[0]))
    roles = [*trust["reviewers"].values(), *policy["custodians"].values()]
    reserved = set(initial) | trust["revoked"] | {key_id(k) for k in roles}
    for change, _ in custody.checkpoints:
        if change is not None:
            seat = change.role if isinstance(change, Succession) else "operator"
            active[SEATS.index(seat)] = key_id(change.successor)
            reserved.add(key_id(change.successor))
    ids = [key_id(k) for k in keepers]
    if len(ids) != 2 or len(set(ids)) != 2 or reserved.intersection(ids):
        raise ValueError("two independent keepers required")
    return json.dumps([DOMAIN, trust["identity"], policy_head, archive.version, expected_receipt,
                       archive.head, archive.coverage, initial, active, ids],
                      separators=(",", ":")).encode("ascii")


def reconcile(data, approvals, *, keepers, copies, expected_deposit, unavailable, **history):
    """Confirm the last approved state only. No replacement keys or issuance rights."""
    losses = tuple(unavailable)
    if len(losses) < 2 or len(set(losses)) != len(losses) or not set(losses) <= set(SEATS):
        raise ValueError("declare distinct unavailable custody roles")
    copies = tuple(copies)
    if len(copies) != 2:
        raise ValueError("exactly two signed custody copies required")
    keepers = tuple(keepers)
    message = deposit(data, approvals, keepers=keepers, **history)
    if receipt(message) != expected_deposit:
        raise ValueError("unexpected deposit pin")
    for key, (body, signature) in zip(keepers, copies, strict=True):
        if body != message:
            raise ValueError("custody copies disagree")
        verify_armor(body, signature, key, DOMAIN)
    _, identity, _, version, tip, head, _, _, active, _ = json.loads(message)
    affected = tuple((seat, key) for seat, key in zip(SEATS, active, strict=True) if seat in losses)
    return FrozenHistory(identity, version, tip, head, expected_deposit, affected)
