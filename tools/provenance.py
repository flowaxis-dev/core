"""Candidate evidence only. Compare with independently obtained GitHub run data."""
import hashlib
from datetime import datetime, timedelta
import sqlite3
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
                subject="zip" if kind == "zip" else "oci-manifest", sha256=digest)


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
    if (fingerprint(record) != fingerprint(expected) or record["matrix"] != fingerprint(MATRIX)
            or record["event"] != run["event"]):
        raise ValueError("stale or mismatched evidence")


def check_pair(push, pull, *, artifact, now):
    """Check independent push and PR observations against locally verified ZIP or OCI manifest bytes.

    Each observation is (reported manifest, API run, independently expected manifest).
    The caller owns the clock, snapshot and persistent SQLite connection.
    """
    subjects = {"zip": "zip", "oci": "oci-manifest"}
    digest = hashlib.sha256(artifact).hexdigest()
    if not artifact:
        raise ValueError("empty artifact")
    for observation, event, workflow in ((push, "push", "pilot"), (pull, "pull_request", "check")):
        record, run, expected = observation
        verify_run(record, run, workflow=f".github/workflows/{workflow}.yml", expected=expected)
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if not timedelta(0) <= now - created <= timedelta(hours=24):
            raise ValueError("stale or future evidence")
        if (record["event"] != event or record["caller"] != record["revision"]
                or record["kind"] not in subjects or record["subject"] != subjects[record["kind"]]
                or record["sha256"] != digest or run["head_repository"]["id"] != record["repository_id"]):
            raise ValueError("wrong origin or bytes")
    a, b = push[0], pull[0]
    shared = ("repository_id", "head", "tree", "config", "locks", "matrix", "core", "profile", "arch", "kind")
    if (a["run"] == b["run"] or a["revision"] != a["head"] or b["revision"] == b["head"]
            or any(a[k] != b[k] for k in shared)):
        raise ValueError("incompatible runs")
    return fingerprint([a, b])


def verify_pair(push, pull, *, artifact, ledger, now):
    receipt = check_pair(push, pull, artifact=artifact, now=now)
    a, b = push[0], pull[0]
    try:
        with ledger:
            ledger.execute("CREATE TABLE IF NOT EXISTS evidence "
                           "(repo INTEGER, run INTEGER, profile TEXT, receipt TEXT, PRIMARY KEY(repo, run, profile))")
            ledger.executemany("INSERT INTO evidence VALUES (?, ?, ?, ?)",
                               [(x["repository_id"], x["run"], x["profile"], receipt) for x in (a, b)])
    except sqlite3.IntegrityError as exc:
        raise ValueError("replayed evidence") from exc
    return receipt


if __name__ == "__main__":
    record = manifest(os.environ)
    # job.workflow_sha is the tag object when the caller pins an annotated tag, so compare the
    # commit it names. The record keeps the original SHA, as referenced_workflows reports it.
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    named = subprocess.run(["git", "rev-parse", "--verify", record["core"] + "^{commit}"],
                           capture_output=True, text=True)
    if named.returncode or named.stdout.strip() != head:
        raise SystemExit("library checkout mismatch")
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":"))
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("record=" + encoded, file=out)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
        print("    " + encoded, file=out)
    print("FLOWAXIS_EVIDENCE " + encoded)
