"""Detached operator receipts for archived CI evidence. No private keys here."""
from hashlib import sha384
import json

from offline.archive import _decode
from offline.guard import verify_armor
from offline.renewal import review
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


def inspect_references(data, approvals, *, trust, policy_head, roots, seals, records,
                       operator, expected_receipt):
    """Rebuild every signed reference and require the independently retained latest receipt."""
    archive = review(data, approvals, trust=trust, policy_head=policy_head)
    policy = json.loads(_decode(json.loads(data)[0]))
    roles = [*trust["reviewers"].values(), *policy["custodians"].values()]
    if key_id(operator) in trust["revoked"] | {key_id(k) for k in roles}:
        raise ValueError("ineligible reference operator")
    previous = ""
    for root, seal, (message, signature) in zip(roots, seals, records, strict=True):
        if not 0 < len(message) <= 2048:
            raise ValueError("invalid reference length")
        verify_armor(message, signature, operator, DOMAIN)
        fields = json.loads(message)
        expected = [DOMAIN, trust["identity"], policy_head, previous, archive.version + 1,
                    seal.algorithm, sha384(root).hexdigest()]
        if not isinstance(fields, list) or fields[:7] != expected:
            raise ValueError("unexpected root or reference order")
        archive = archive._advance(root, seal)
        if message != statement(trust["identity"], policy_head, previous, archive):
            raise ValueError("unexpected archive commitments")
        previous = receipt(message)
    if not previous or previous != expected_receipt:
        raise ValueError("missing or stale reference receipt")
    return archive
