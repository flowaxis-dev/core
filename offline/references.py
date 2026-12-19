"""Detached operator receipts for archived CI evidence. No private keys here."""
from dataclasses import dataclass
from hashlib import sha384
import json

from offline.archive import _decode
from offline.guard import verify_armor
from offline.renewal import review
from offline.trust import Recovery, Transfer
from offline.witness import key_id

DOMAIN = "flowaxis-ci-archive-references-v1"


def statement(identity, policy_head, previous, archive):
    """Send only these fields to a separate custodian for independent approval."""
    if not archive.version or bool(previous) != (archive.version > 1):
        raise ValueError("missing archive or previous reference")
    seal, _, root = archive.last
    return json.dumps([DOMAIN, identity, policy_head, previous, archive.version, seal.algorithm,
                       sha384(root).hexdigest(), archive.head, archive.coverage],
                      separators=(",", ":")).encode("ascii")


def receipt(message):
    return sha384(message).hexdigest()


HANDOVER = "flowaxis-ci-reference-handover-v1"
CUSTODY = "flowaxis-ci-reference-custody-v1"


@dataclass(frozen=True)
class Custody:
    witness: str
    guardians: tuple[str, str]
    checkpoints: tuple


def handover(identity, policy_head, version, previous, operator, successor, reason, guardians):
    if reason not in ("planned", "lost", "compromised"):
        raise ValueError("unknown operator change")
    return json.dumps([HANDOVER, identity, policy_head, version, previous, key_id(operator),
                       key_id(successor), reason, [key_id(k) for k in guardians]],
                      separators=(",", ":")).encode("ascii")


def checkpoint(identity, policy_head, version, previous, operator, guardians, message, mandate=None):
    return json.dumps([CUSTODY, identity, policy_head, version, previous, key_id(operator),
                       [key_id(k) for k in guardians], receipt(message),
                       receipt(mandate) if mandate is not None else None],
                      separators=(",", ":")).encode("ascii")


def _operators(identity, policy_head, operator, records, custody, excluded, expected_tip):
    guardians = custody.guardians
    reserved = {key_id(k) for k in (operator, custody.witness, *guardians)}
    if len(guardians) != 2 or len(reserved) != 4 or reserved & excluded:
        raise ValueError("independent reference roles required")
    tip = ""
    operators = []
    for version, ((message, _), (change, signature)) in enumerate(
            zip(records, custody.checkpoints, strict=True), 1):
        mandate = None
        if change is not None:
            if not tip or not isinstance(change, (Transfer, Recovery)):
                raise ValueError("invalid operator change")
            successor = key_id(change.successor)
            if successor in reserved or successor in excluded:
                raise ValueError("ineligible successor")
            if isinstance(change, Recovery):
                if change.reason not in ("lost", "compromised") or len(change.approvals) != 2:
                    raise ValueError("invalid operator recovery")
                reason, keys, approvals = change.reason, guardians, change.approvals
            else:
                reason, keys, approvals = "planned", (operator,), (change.release,)
            mandate = handover(identity, policy_head, version, tip, operator, change.successor,
                               reason, guardians)
            for key, approval in zip(keys, approvals, strict=True):
                verify_armor(mandate, approval, key, HANDOVER)
            verify_armor(mandate, change.acceptance, change.successor, HANDOVER)
            operator = change.successor
            reserved.add(successor)
        body = checkpoint(identity, policy_head, version, tip, operator, guardians, message, mandate)
        verify_armor(body, signature, custody.witness, CUSTODY)
        tip = receipt(body)
        operators.append(operator)
    if not tip or tip != expected_tip:
        raise ValueError("stale reference custody")
    return operators


def inspect_references(data, approvals, *, trust, policy_head, roots, seals, records,
                       operator, expected_receipt, custody=None):
    """Rebuild every signed reference and require the independently retained latest receipt."""
    archive = review(data, approvals, trust=trust, policy_head=policy_head)
    policy = json.loads(_decode(json.loads(data)[0]))
    roles = [*trust["reviewers"].values(), *policy["custodians"].values()]
    excluded = trust["revoked"] | {key_id(k) for k in roles}
    if key_id(operator) in excluded:
        raise ValueError("ineligible reference operator")
    records = tuple(records)
    operators = ([operator] * len(records) if custody is None else
                 _operators(trust["identity"], policy_head, operator, records, custody, excluded,
                            expected_receipt))
    previous = ""
    for root, seal, (message, signature), signer in zip(roots, seals, records, operators, strict=True):
        if not 0 < len(message) <= 2048:
            raise ValueError("invalid reference length")
        verify_armor(message, signature, signer, DOMAIN)
        fields = json.loads(message)
        expected = [DOMAIN, trust["identity"], policy_head, previous, archive.version + 1,
                    seal.algorithm, sha384(root).hexdigest()]
        if not isinstance(fields, list) or fields[:7] != expected:
            raise ValueError("unexpected root or reference order")
        archive = archive._advance(root, seal)
        if message != statement(trust["identity"], policy_head, previous, archive):
            raise ValueError("unexpected archive commitments")
        previous = receipt(message)
    if not previous or (custody is None and previous != expected_receipt):
        raise ValueError("missing or stale reference receipt")
    return archive
