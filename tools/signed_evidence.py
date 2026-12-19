"""Detached offline reviewer signatures. Never load a signing key on a Feature runner."""
from pathlib import Path
import subprocess
import tempfile

from tools.provenance import check_pair, fingerprint, verify_pair

NAMESPACE = "flowaxis-offline-evidence-v1"


def statement(push, pull):
    # Include the API fields used to evaluate recency and source identity.
    return fingerprint([{"record": record, "created_at": run["created_at"], "path": run["path"],
                         "origin": run["head_repository"]["id"]}
                        for record, run, _ in (push, pull)]).encode("ascii")


def sign(push, pull, *, artifact, now, private_key):
    check_pair(push, pull, artifact=artifact, now=now)
    return sign_message(statement(push, pull), private_key, NAMESPACE)


def sign_message(message, private_key, namespace):
    return subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(private_key), "-n", namespace],
                          input=message, capture_output=True, check=True, timeout=15).stdout


def verify_signature(push, pull, signature, trusted_key):
    verify_message(statement(push, pull), signature, trusted_key, NAMESPACE)


def verify_message(message, signature, trusted_key, namespace):
    # The public key is an independent policy input, never supplied by the bundle.
    fields = trusted_key.split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519" or not 0 < len(signature) <= 4096:
        raise ValueError("invalid trust policy or signature")
    with tempfile.TemporaryDirectory() as tmp:
        policy, detached = Path(tmp) / "allowed", Path(tmp) / "evidence.sig"
        policy.write_text(f"reviewer ssh-ed25519 {fields[1]}\n", encoding="ascii")
        detached.write_bytes(signature)
        result = subprocess.run(["ssh-keygen", "-Y", "verify", "-n", namespace, "-I", "reviewer",
                                 "-f", str(policy), "-s", str(detached)], input=message,
                                capture_output=True, timeout=15)
        if result.returncode:
            raise ValueError("untrusted offline signature")


def consume(push, pull, *, artifact, now, ledger, signature, trusted_key):
    verify_signature(push, pull, signature, trusted_key)
    return verify_pair(push, pull, artifact=artifact, now=now, ledger=ledger)
