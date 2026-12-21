"""Synthetic build finalizer and separate receiver. No key survives the producer."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import time

from tools.custody import Origin, claim, inspect_bundle, seal


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("seal", "consume", "inspect"))
    parser.add_argument("profile", choices=("aws-lambda", "aws-python", "aws-ecs"))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--build-digest")
    parser.add_argument("--pin")
    args = parser.parse_args()
    root = Path("examples") / args.profile
    if git("status", "--porcelain", "--untracked-files=all", "--", "examples", "tools", "contracts", "integration"):
        raise ValueError("use a clean checkout")
    revision = git("rev-parse", "HEAD")
    origin = Origin(42, revision, git("rev-parse", "HEAD^{tree}"), revision, 101, 1,
                    "v1.0.0", args.profile, "prod")
    store = args.workspace / "transport"
    control = args.workspace / (args.profile + ".policy")
    now = int(time.time())
    if args.mode == "seal":
        if not args.artifact or not args.build_digest:
            parser.error("expected a completed build and its digest")
        store.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "origin"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "offline", "-N", "", "-f", str(key)],
                           check=True)
            public = key.with_suffix(".pub").read_text()
            path, receipt = seal(store, origin, root, args.artifact, private_key=key,
                                 build_digest=args.build_digest, now=now)
        policy = dict(trusted_key=public, receipt=receipt)
        record, _ = inspect_bundle(path, origin, root, **policy, now=now)
        data = json.dumps(dict(file=path.name, **policy), sort_keys=True).encode()
        with control.open("xb") as out:
            out.write(data)
        print(sha256(data).hexdigest())
        return

    data = control.read_bytes()
    if sha256(data).hexdigest() != args.pin:
        raise ValueError("wrong out-of-band policy pin")
    policy = json.loads(data)
    path = store / policy.pop("file")
    if args.mode == "inspect":
        record, _ = inspect_bundle(path, origin, root, **policy, now=now)
    else:
        record, payload = claim(path, origin, root, **policy, now=now,
                                ledger=args.workspace / "consumer.sqlite", consumer_run=102)
        destination = args.workspace / "received"
        destination.mkdir(exist_ok=True)
        output = destination / (args.profile + (".tar" if args.profile == "aws-ecs" else ".zip"))
        with output.open("xb") as out:
            out.write(payload)
        if sha256(output.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError("receiver readback failed")
    print(args.profile, policy["receipt"], record["sha256"], record["subject"])


if __name__ == "__main__":
    main()
