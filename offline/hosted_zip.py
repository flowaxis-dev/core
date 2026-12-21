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
    origin, = run["pull_requests"]
    if (run["conclusion"] != conclusion or origin["number"] != pr["number"]
            or any(origin[k]["repo"]["id"] != REPO or origin[k]["sha"] != pr[k]["sha"]
                   or origin[k]["ref"] != pr[k]["ref"] for k in ("head", "base"))):
        raise ValueError("unqualified PR")
    return run


def artifact(page, run, now):
    item, = page["artifacts"]
    owner = item["workflow_run"]
    if (page["total_count"] != 1 or owner["id"] != run["id"]
            or owner["repository_id"] != REPO or owner["head_repository_id"] != REPO
            or owner["head_sha"] != run["head_sha"] or item["expired"] is not False
            or item["name"] != f"lambda-{run['id']}-1.zip"
            or type(item["id"]) is not int or item["id"] <= 0
            or not 0 < item["size_in_bytes"] <= 50 * 1024**2
            or datetime.fromisoformat(item["expires_at"]).timestamp() <= now):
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


def evidence(run, pr, revision, *, ref='HEAD'):
    source = run["id"]
    head = run["head_sha"]
    jobs = api(f"runs/{source}/attempts/1/jobs?per_page=100")["jobs"]
    preview, = [j for j in jobs if j["name"] == PREVIEW and j["conclusion"] == "success"]
    log = subprocess.check_output(["gh", "run", "view", str(source), "-R", PROJECT,
                                   "--job", str(preview["id"]), "--log"], encoding="utf-8", timeout=90)
    record, = [json.loads(line.split("FLOWAXIS_EVIDENCE ", 1)[1]) for line in log.splitlines()
               if line.startswith(PREVIEW + "\t") and "FLOWAXIS_EVIDENCE {" in line]
    now = int(time.time())
    item = artifact(api(f"runs/{source}/artifacts"), run, now)
    fixture = Path("examples/aws-lambda")
    inputs = prepare(fixture, pr["head"]["ref"])

    def git(ref):
        return subprocess.check_output(["git", "rev-parse", ref], text=True).strip()

    def blob(name):
        # Feature hashes Linux checkout bytes. Avoid platform checkout conversions.
        return sha256(subprocess.check_output(["git", "cat-file", "blob", f"{ref}:{fixture.as_posix()}/{name}"])).hexdigest()

    candidate = Candidate(source, head, revision, git(ref + "^{tree}"),
                          git(ref + ":" + fixture.as_posix()), blob("pipeline.yaml"),
                          fingerprint({name: blob(name) for name in inputs["locks"]}))
    candidate.verify(record, run, record["sha256"], now, hosted=True)
    if not re.fullmatch("[0-9a-f]{64}", record["sha256"]) or item["digest"] != "sha256:" + record["sha256"]:
        raise ValueError("Feature and artifact digest differ")
    return dict(producer=source, artifact=item["id"], digest=record["sha256"])


if __name__ == "__main__":
    pr = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
    values = select(os.environ, pr)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in values.items():
            print(f"{key}={value}", file=out)
