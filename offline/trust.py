"""Detached policy history for offline CI artifact inspection."""
from hashlib import sha256
import json
import re

from offline.archive import load_trust
from offline.guard import verify_armor
from offline.witness import key_id
from tools.signed_evidence import sign_message

DOMAIN = "flowaxis-ci-review-policy-v1"


def statement(identity, version, previous, raw):
    return json.dumps([identity, version, previous, sha256(raw).hexdigest()],
                      separators=(",", ":")).encode("ascii")


def endorse(identity, version, previous, raw, private_key):
    """Run only under the separate policy owner after reviewing the exact policy."""
    message = statement(identity, version, previous, raw)
    return sha256(message).hexdigest(), sign_message(message, private_key, DOMAIN)


def verify_policy(entries, *, identity, owner, expected_head, original_pin):
    """Replay from an independently approved baseline. Only revocations may accumulate."""
    owner_id = key_id(owner)
    previous = ""
    baseline = None
    denied = frozenset()
    for version, (raw, signature) in enumerate(entries, 1):
        if type(raw) is not bytes or len(raw) > 16384:
            raise ValueError("invalid policy size")
        message = statement(identity, version, previous, raw)
        verify_armor(message, signature, owner, DOMAIN)
        digest = sha256(raw).hexdigest()
        policy = load_trust(raw, expected_pin=original_pin if version == 1 else digest, identity=identity)
        current = policy.pop("revoked")
        if (not all(isinstance(k, str) and re.fullmatch("[a-f0-9]{64}", k) for k in current)
                or not denied.issubset(current) or owner_id in current):
            raise ValueError("invalid revocation history")
        if baseline is None:
            baseline = policy
            keys = {key_id(key) for key in policy["reviewers"].values()}
            if owner_id in keys or len(keys) != 3 or len(policy["reviewers"]) != 3:
                raise ValueError("invalid reviewer enrollment")
        elif policy != baseline or denied == current:
            raise ValueError("only additional revocations allowed")
        denied = current
        previous = sha256(message).hexdigest()
    if baseline is None or previous != expected_head:
        raise ValueError("missing or stale policy")
    # Keep the policy owner out of both custody and review roles.
    return dict(baseline, revoked=denied | {owner_id})
