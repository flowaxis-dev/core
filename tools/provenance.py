"""Candidate evidence only. Compare with independently obtained GitHub run data."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

MATRIX = json.loads((Path(__file__).resolve().parents[1] / "contracts/compatibility.json").read_text())


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def manifest(env):
    kind = env["KIND"]
    if kind not in ("zip", "oci") or env["ARCH"] not in ("amd64", "arm64"):
        raise ValueError("unsupported artifact")
    digest = env["ZIP"] if kind == "zip" else env["IMAGE"]
    locks = json.loads(env["LOCKS"])
    if not locks or not all(re.fullmatch("[a-f0-9]{64}", s)
                            for s in [digest, env["CONFIG"], *locks.values()]):
        raise ValueError("missing digest")
    if not all(re.fullmatch("[a-f0-9]{40}", env[k])
               for k in ("TREE", "GITHUB_SHA", "HEAD_SHA", "CORE_SHA", "GITHUB_WORKFLOW_SHA")):
        raise ValueError("missing workflow or source revision")
    return dict(repository_id=int(env["GITHUB_REPOSITORY_ID"]), run=int(env["GITHUB_RUN_ID"]),
                attempt=int(env["GITHUB_RUN_ATTEMPT"]), event=env["GITHUB_EVENT_NAME"],
                revision=env["GITHUB_SHA"], head=env["HEAD_SHA"], tree=env["TREE"],
                caller=env["GITHUB_WORKFLOW_SHA"], core=env["CORE_SHA"],
                profile=env["PROFILE"], config=env["CONFIG"], locks=fingerprint(locks),
                matrix=fingerprint(MATRIX), kind=kind, arch=env["ARCH"],
                subject="zip" if kind == "zip" else "image-config", sha256=digest)


def verify_run(record, run, *, workflow, expected):
    """Use repository policy and observed bytes separately from the supplied evidence."""
    if (run["status"] != "completed" or run["conclusion"] != "success"
            or run["event"] not in ("pull_request", "push") or run["path"] != workflow
            or run["repository"]["id"] != expected["repository_id"] or run["id"] != expected["run"]
            or run["run_attempt"] != expected["attempt"] or run["head_sha"] != expected["head"]):
        raise ValueError("untrusted workflow run")
    refs = [w["sha"] for w in run["referenced_workflows"]
            if w["path"].split("@")[0] == "flowaxis-dev/core/.github/workflows/feature.yml"]
    if refs != [expected["core"]]:
        raise ValueError("wrong reusable workflow")
    if (record != expected or record["matrix"] != fingerprint(MATRIX)
            or record["event"] != run["event"]):
        raise ValueError("stale or mismatched evidence")


if __name__ == "__main__":
    record = manifest(os.environ)
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != record["core"]:
        raise SystemExit("library checkout mismatch")
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"))
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("record=" + encoded, file=out)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
        print("    " + encoded, file=out)
    print("FLOWAXIS_EVIDENCE " + encoded)
