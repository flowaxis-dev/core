"""Read-only runner exercise for one public, reviewed fixture. No deployment authority."""
from base64 import b64decode, b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from integration.custody_run import git
from tools.custody import Origin, inspect_bundle, seal

ROOT = Path("examples/aws-python")
REPO = 1500091493
DIGEST = "638569cf4243a9932d6b2d5b9c3ab02d347b5cb96f3f94afe7f95094233a7d60"


def context(env, event, revision, tree):
    pr = event["pull_request"]
    if (env["GITHUB_EVENT_NAME"] != "pull_request"
            or env["GITHUB_REPOSITORY"] != "flowaxis-dev/core"
            or env["GITHUB_REPOSITORY_ID"] != str(REPO)
            or env["GITHUB_WORKFLOW_REF"].split("@")[0] != "flowaxis-dev/core/.github/workflows/check.yml"
            or env["GITHUB_REF"] != f"refs/pull/{pr['number']}/merge"
            or pr["head"]["repo"]["id"] != REPO or pr["base"]["repo"]["id"] != REPO
            or not re.fullmatch(r"main|release/(?:(?:0|[1-9][0-9]*)\.){2}(?:0|[1-9][0-9]*)", pr["base"]["ref"])
            or env["RUNNER_ENVIRONMENT"] != "github-hosted"
            or revision != env["REVIEWED_SHA"]):
        raise ValueError("unapproved runner context")
    # The fixture and the executor both come from the pinned checkout, never the PR.
    return Origin(REPO, revision, tree, revision, int(env["GITHUB_RUN_ID"]),
                  int(env["GITHUB_RUN_ATTEMPT"]), "v1.0.0", "aws-python", "hom")


def decode(value):
    if not 0 < len(value) <= 16384:
        raise ValueError("missing or oversized transfer")
    return b64decode(value, validate=True)


def encode(value):
    return b64encode(value).decode("ascii")


def issue(origin, data, work, now):
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("unexpected fixture")
    artifact = work / "fixture.zip"
    with artifact.open("xb") as out:
        out.write(data)
    with tempfile.TemporaryDirectory(dir=work) as secret:
        key = Path(secret) / "issuer"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "fixture",
                        "-f", str(key)], check=True)
        path, receipt = seal(work, origin, ROOT, artifact, build_digest=DIGEST, private_key=key, now=now)
        public = key.with_suffix(".pub").read_text()
    raw = path.read_bytes()
    control = dict(trusted_key=public, receipt=receipt, address=sha256(raw).hexdigest())
    return encode(raw), encode(json.dumps(control).encode())


def receive(origin, blob, control, work, now):
    raw = decode(blob)
    policy = json.loads(decode(control))
    address = sha256(raw).hexdigest()
    if address != policy.pop("address"):
        raise ValueError("wrong envelope address")
    path = work / address
    with path.open("xb") as out:
        out.write(raw)
    record, payload = inspect_bundle(path, origin, ROOT, now=now, **policy)
    if record["sha256"] != DIGEST or sha256(path.read_bytes()).hexdigest() != address:
        raise ValueError("readback mismatch")
    return payload


def main():
    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    origin = context(env, event, git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}"))
    now = int(time.time())
    with tempfile.TemporaryDirectory() as tmp:
        if sys.argv[1:] == ["issue"]:
            blob, control = issue(origin, decode(env["FIXTURE"]), Path(tmp), now)
            with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                print("blob=" + blob, "control=" + control, sep="\n", file=out)
        elif sys.argv[1:] == ["receive"]:
            payload = receive(origin, env["BLOB"], env["CONTROL"], Path(tmp), now)
            print("Verified public fixture", sha256(payload).hexdigest(), origin.run, origin.attempt)
        else:
            raise ValueError("unknown role")


if __name__ == "__main__":
    main()
