"""Select the public Go ZIP from the independent Library checks run for this PR."""
from datetime import datetime
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import subprocess
import time

from offline.go_zip import Candidate, REPO
from tools.feature import prepare
from tools.gate import RELEASE
from tools.provenance import fingerprint

PROJECT = "flowaxis-dev/core"
BUILD = "integration (examples/aws-lambda) / build"
PREVIEW = "integration (examples/aws-lambda) / preview"


def api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{PROJECT}/actions/{path}"], timeout=30))


def producer(page, pr, receiver, *, source_head=None, workflow="check.yml"):
    return observed_run(page, pr, receiver, source_head, workflow, "success")


def observed_run(page, pr, receiver, source_head, workflow, conclusion):
    if page["total_count"] != len(page["workflow_runs"]):
        raise ValueError("incomplete run inventory")
    matches = [r for r in page["workflow_runs"] if r["path"] == f".github/workflows/{workflow}"]
    if not matches:
        return None
    run, = matches
    if (run["id"] == receiver or run["run_attempt"] != 1 or run["event"] != "pull_request"
            or run["repository"]["id"] != REPO or run["head_repository"]["id"] != REPO
            or run["head_sha"] != (source_head or pr["head"]["sha"])):
        raise ValueError("wrong producer")
    if run["status"] != "completed":
        return None
    if not run["pull_requests"] and pr.get("merged_at"):
        # GitHub drops the run association after the merge. Bind the branch and a run that predates it.
        if (run["conclusion"] != conclusion or run["head_branch"] != pr["head"]["ref"]
                or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", run["created_at"])
                or run["created_at"] >= pr["merged_at"]):
            raise ValueError("unqualified PR")
        return run
    origin, = run["pull_requests"]
    if (run["conclusion"] != conclusion or origin["number"] != pr["number"]
            or any(origin[k]["repo"]["id"] != REPO or origin[k]["sha"] != pr[k]["sha"]
                   or origin[k]["ref"] != pr[k]["ref"] for k in ("head", "base"))):
        raise ValueError("unqualified PR")
    return run


def artifact(page, run, now):
    item, = page["artifacts"]
    owner = item["workflow_run"]
    expires = datetime.fromisoformat(item["expires_at"])
    if (page["total_count"] != 1 or owner["id"] != run["id"]
            or owner["repository_id"] != REPO or owner["head_repository_id"] != REPO
            or owner["head_sha"] != run["head_sha"] or item["expired"] is not False
            or item["name"] != f"lambda-{run['id']}-1.zip"
            or type(item["id"]) is not int or item["id"] <= 0
            or not 0 < item["size_in_bytes"] <= 50 * 1024**2
            or expires.tzinfo is None or expires.timestamp() <= now):
        raise ValueError("unexpected or expired artifact")
    return item


def select(env, pr):
    if (env["GITHUB_EVENT_NAME"] != "pull_request" or env["GITHUB_REPOSITORY"] != PROJECT
            or env["GITHUB_RUN_ATTEMPT"] != "1" or not RELEASE.fullmatch(pr["base"]["ref"])
            or any(pr[k]["repo"]["id"] != REPO for k in ("head", "base"))):
        raise ValueError("internal release PR required")
    head = pr["head"]["sha"]
    for _ in range(48):
        page = api(f"runs?event=pull_request&head_sha={head}&per_page=100")
        run = producer(page, pr, int(env["GITHUB_RUN_ID"]))
        if run is not None:
            break
        time.sleep(15)
    else:
        raise ValueError("producer timeout")

    return evidence(run, pr, env["GITHUB_SHA"])


def job_log(page, run, name):
    if page["total_count"] != len(page["jobs"]):
        raise ValueError("incomplete job inventory")
    job, = [j for j in page["jobs"] if j["name"] == name]
    if (job["run_id"] != run["id"] or job["run_attempt"] != 1 or job["head_sha"] != run["head_sha"]
            or job["status"] != "completed" or job["conclusion"] != "success"):
        raise ValueError("unqualified producer job")
    return subprocess.check_output(["gh", "run", "view", str(run["id"]), "-R", PROJECT,
                                    "--job", str(job["id"]), "--log"], encoding="utf-8", timeout=90)


def verify_upload(log, item, digest):
    # The pinned upload action emits one digest and one finalization for this job.
    lines = [line for line in log.splitlines() if line.startswith(BUILD + "\t")]
    receipts = [line.split("Z Artifact ", 1)[1] for line in lines
                if "Z Artifact " in line and " successfully finalized. Artifact ID " in line]
    hashes = [line.split("Z SHA256 digest of uploaded artifact is ", 1)[1] for line in lines
              if "Z SHA256 digest of uploaded artifact is " in line]
    if receipts != [f"{item['name']} successfully finalized. Artifact ID {item['id']}"] or hashes != [digest]:
        raise ValueError("missing or mismatched ZIP upload receipt")


def dependency_locks(locks, blob):
    if not {"app/go.mod", "app/go.sum"} <= locks.keys():
        raise ValueError("missing Go dependency locks")
    original = {name: blob(name) for name in locks}
    if original != locks:
        raise ValueError("changed dependency locks")
    return fingerprint(original)


def evidence(run, pr, revision, *, ref='HEAD'):
    source = run["id"]
    head = run["head_sha"]
    jobs = api(f"runs/{source}/attempts/1/jobs?per_page=100")
    log = job_log(jobs, run, PREVIEW)
    record, = [json.loads(line.split("FLOWAXIS_EVIDENCE ", 1)[1]) for line in log.splitlines()
               if line.startswith(PREVIEW + "\t") and "FLOWAXIS_EVIDENCE {" in line]
    upload = job_log(jobs, run, BUILD)
    fixture = Path("examples/aws-lambda")
    inputs = prepare(fixture, pr["head"]["ref"])

    def git(ref):
        return subprocess.check_output(["git", "rev-parse", ref], text=True).strip()

    def blob(name):
        # Feature hashes Linux checkout bytes. Avoid platform checkout conversions.
        return sha256(subprocess.check_output(["git", "cat-file", "blob", f"{ref}:{fixture.as_posix()}/{name}"])).hexdigest()

    candidate = Candidate(source, head, revision, git(ref + "^{tree}"),
                          git(ref + ":" + fixture.as_posix()), blob("pipeline.yaml"),
                          dependency_locks(inputs["locks"], blob))
    inventory = api(f"runs/{source}/artifacts")
    now = time.time()
    item = artifact(inventory, run, now)
    candidate.verify(record, run, record["sha256"], now, hosted=True)
    if not re.fullmatch("[0-9a-f]{64}", record["sha256"]) or item["digest"] != "sha256:" + record["sha256"]:
        raise ValueError("Feature and artifact digest differ")
    verify_upload(upload, item, record["sha256"])
    print("Verified Go ZIP origin", source, head, revision, item["id"], record["sha256"], candidate.locks)
    return dict(producer=source, artifact=item["id"], digest=record["sha256"])


if __name__ == "__main__":
    pr = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
    values = select(os.environ, pr)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in values.items():
            print(f"{key}={value}", file=out)
