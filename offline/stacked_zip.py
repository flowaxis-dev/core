"""Read-only exercise with stacked draft PRs. Never authorize real delivery."""
import json
import os
from pathlib import Path
import re
import subprocess

from offline.hosted_zip import PROJECT, REPO, api, producer
from offline.revision_promotion import INPUTS, ROOT, git, qualified, simulate
from tools.gate import RELEASE

FEATURE = "feature/offline-foundation"
STAGES = {FEATURE: "feature/rehearse-release", "feature/rehearse-release": "feature/rehearse-main"}


def pull(branch):
    owner = PROJECT.split("/")[0]
    pr, = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{PROJECT}/pulls?state=open&head={owner}:{branch}"], timeout=30))
    if (pr["state"] != "open" or pr["draft"] is not True or pr["head"]["ref"] != branch
            or any(pr[k]["repo"]["id"] != REPO or not re.fullmatch("[0-9a-f]{40}", pr[k]["sha"])
                   for k in ("head", "base"))):
        raise ValueError("internal draft required")
    return pr


def link(parent, child, *, advanced=False):
    base, head = parent["head"]["sha"], child["head"]["sha"]
    observed = child["base"]["sha"]
    if (child["base"]["ref"] != parent["head"]["ref"]
            or STAGES[parent["head"]["ref"]] != child["head"]["ref"]):
        raise ValueError("draft base changed")
    if observed != base and (not advanced or git("merge-base", observed, base) != observed):
        raise ValueError("draft base changed")
    anchor = git("merge-base", base, head)
    if advanced and git("merge-base", anchor, observed) != anchor:
        raise ValueError("reported base predates fork")
    span = f"{anchor}..{head}"
    if ((not advanced and anchor != base) or git("rev-list", "--merges", span)
            or int(git("rev-list", "--count", span)) < 2
            or git("log", "-1", "--format=%H", span, "--", ".", ":(exclude)docs/rehearsal/*.md")):
        raise ValueError("expected a linear documentation-only draft")
    return anchor


def receipt(pr, receiver, workflow, expected):
    head = pr["head"]["sha"]
    run = producer(api(f"runs?event=pull_request&head_sha={head}&per_page=100"),
                   pr, receiver, workflow=workflow)
    if not run:
        raise ValueError("upstream check unavailable")
    log = subprocess.check_output(["gh", "run", "view", str(run["id"]), "-R", PROJECT, "--log"],
                                  encoding="utf-8", timeout=90)
    if sum(line.endswith(" " + expected) for line in log.splitlines()) != 1:
        raise ValueError("missing or ambiguous upstream receipt")


def select(event, env):
    current = event["pull_request"]
    if (env["GITHUB_REPOSITORY"] != PROJECT or env["GITHUB_EVENT_NAME"] != "pull_request"
            or env["GITHUB_RUN_ATTEMPT"] != "1" or current["draft"] is not True
            or any(current[k]["repo"]["id"] != REPO for k in ("head", "base"))
            or STAGES.get(current["base"]["ref"]) != current["head"]["ref"]):
        raise ValueError("unexpected rehearsal event")
    feature = pull(FEATURE)
    release = pull(STAGES[FEATURE])
    main = pull(STAGES[STAGES[FEATURE]]) if current["base"]["ref"] != FEATURE else None
    live = main or release
    if (not RELEASE.fullmatch(feature["base"]["ref"])
            or len({p["number"] for p in (feature, release, main) if p}) != (3 if main else 2)
            or current["number"] != live["number"]
            or any(current[k]["sha"] != live[k]["sha"] for k in ("head", "base"))
            or git("rev-parse", "HEAD") != env["GITHUB_SHA"]
            or git("show", "-s", "--format=%P", "HEAD").split() != [live[k]["sha"] for k in ("base", "head")]
            or git("rev-parse", "HEAD^{tree}") != git("rev-parse", live["head"]["sha"] + "^{tree}")):
        raise ValueError("stale PR chain or candidate")
    link(feature, release)
    if main:
        link(release, main)
    receiver = int(env["GITHUB_RUN_ID"])
    origin = git("log", "-1", "--first-parent", "--format=%H", feature["head"]["sha"], "--", *INPUTS)
    if not re.fullmatch("[0-9a-f]{40}", origin):
        raise ValueError("no Feature input revision")
    values = qualified(feature, origin, receiver)
    stamp = f"{values['producer']} {values['artifact']} {values['digest']}"
    receipt(feature, receiver, "receive-lambda.yml", "Promoted original ZIP " + stamp)
    release_head = release["head"]["sha"]
    record = f"{feature['number']} {feature['head']['sha']} {release['number']} {release_head} {stamp}"
    if main:
        receipt(release, receiver, "rehearse-lambda.yml", "Verified Release ZIP " + record)
    return values, feature, origin, release_head, main, record


if __name__ == "__main__":
    env = os.environ
    values, feature, origin, release, main, record = select(json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes()), env)
    if "INCOMING" in env:
        if (str(values["artifact"]) != env["ARTIFACT"] or str(values["producer"]) != env["PRODUCER"]
                or values["digest"] != env["DIGEST"]):
            raise ValueError("selection changed during transfer")
        env.pop("GH_TOKEN", None)
        path, = Path(env["INCOMING"]).iterdir()
        simulate(feature, dict(EXPECTED=values["digest"], EXECUTOR=values["executor"]), path,
                 origin, release, main["head"]["sha"] if main else None, tree=":" + ROOT.as_posix())
        if main:
            print("Verified Main ZIP", main["number"], main["head"]["sha"], record)
        else:
            print("Verified Release ZIP", record)
    else:
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            for key, value in values.items():
                print(f"{key}={value}", file=out)
