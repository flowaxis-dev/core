"""Resume the two documentation drafts against the verified live Feature snapshot."""
import json
import os
from pathlib import Path
import re
import subprocess

from offline.hosted_zip import PROJECT, api, observed_run, producer
from offline.revision_promotion import INPUTS, git, qualified, simulate
from offline.stacked_zip import FEATURE, STAGES, link, pull
from tools.provenance import fingerprint


def previous_origin(pr, before, receiver, *, recover_failed=False):
    page = api(f"runs?event=pull_request&head_sha={before}&per_page=100")
    workflow = "receive-lambda.yml"
    if recover_failed and any(r["path"] == ".github/workflows/" + workflow and r["conclusion"] == "failure"
                              for r in page["workflow_runs"]):
        # One failed non-input commit cannot issue a receipt. Require the exact parent's success.
        for name in ("check.yml", workflow):
            if not observed_run(page, pr, receiver, before, name, "failure"):
                raise ValueError("missing failure evidence")
        parent, = git("show", "-s", "--format=%P", before).split()
        if git("diff", "--name-only", parent, before, "--", *INPUTS):
            raise ValueError("failed input qualification")
        print("Recheck previous successful parent", parent, "after failed checks", before)
        return previous_origin(pr, parent, receiver)
    run = producer(page, pr, receiver, source_head=before, workflow=workflow)
    if not run:
        raise ValueError("missing previous successful handoff")
    log = subprocess.check_output(["gh", "run", "view", str(run["id"]), "-R", PROJECT, "--log"],
                                  encoding="utf-8", timeout=90)
    origin, = re.findall(r" Selected Lambda origin ([0-9a-f]{40}) " + before + r"$", log, re.M)
    return origin


def choose(event, env):
    pr = event["pull_request"]
    head, before = pr["head"]["sha"], event["before"]
    if (not re.fullmatch("[0-9a-f]{40}", before) or head == before
            or git("merge-base", before, head) != before
            or git("rev-list", "--merges", before + ".." + head)):
        raise ValueError("expected a linear Feature advance")
    receiver = int(env["GITHUB_RUN_ID"])
    changed = git("log", "-1", "--format=%H", before + ".." + head, "--", *INPUTS)
    # Only a change of delivery inputs can start a fresh qualification.
    origin = head if changed else previous_origin(pr, before, receiver, recover_failed=True)
    if not changed and (git("merge-base", origin, before) != origin
                        or git("log", "-1", "--format=%H", origin + ".." + head, "--", *INPUTS)):
        raise ValueError("stale origin")
    result = qualified(pr, origin, receiver)
    same_run = result["producer"] == int(env["CURRENT_RUN"])
    same_file = result["artifact"] == int(env["CURRENT_ARTIFACT"])
    if (same_run != bool(changed) or same_file != bool(changed)
            or result["digest"] != env["CURRENT_DIGEST"]):
        raise ValueError("unexpected qualification")
    print("Selected Lambda origin", origin, head)
    return dict(result, origin=origin)


def live_tip(branch):
    ref = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{PROJECT}/git/ref/heads/{branch}"], timeout=30))
    sha = ref["object"]["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("invalid branch tip")
    return sha


def snapshot(current, *, protected=None):
    feature, release, main = [pull(name) for name in (FEATURE, STAGES[FEATURE], STAGES[STAGES[FEATURE]])]
    if (len({p["number"] for p in (feature, release, main)}) != 3
            or feature["number"] != current["number"]
            or any(feature[k]["sha"] != current[k]["sha"] or feature[k]["ref"] != current[k]["ref"]
                   for k in ("head", "base"))):
        raise ValueError("Feature changed")
    # GitHub can report an earlier base on an open draft after its parent advances.
    base, tip = protected or (feature["base"]["sha"], feature["base"]["sha"])
    target = dict(feature["base"], sha=tip)
    for ref in (target, feature["head"], release["head"], main["head"]):
        if live_tip(ref["ref"]) != ref["sha"]:
            raise ValueError("branch moved during resumption")
    for parent, child in ((feature, release), (release, main)):
        anchor = link(parent, child, advanced=True)
        if anchor == base or git("merge-base", anchor, base) != base:
            raise ValueError("unrelated draft")
    return [(p["number"], base["sha"], p["head"]["sha"]) for p, base in
            ((feature, target), (release, feature["head"]), (main, release["head"]))]


def resume(pr, env):
    if (env["GITHUB_RUN_ATTEMPT"] != "1" or pr["head"]["ref"] != FEATURE
            or git("rev-parse", "HEAD") != env["GITHUB_SHA"]
            or git("show", "-s", "--format=%P", "HEAD").split() != [pr[k]["sha"] for k in ("base", "head")]
            or git("rev-parse", "HEAD^{tree}") != git("rev-parse", pr["head"]["sha"] + "^{tree}")):
        raise ValueError("stale checkout")
    origin = env["ORIGIN"]
    values = qualified(pr, origin, int(env["GITHUB_RUN_ID"]))
    if any(str(values[key]) != env[key.upper()] for key in ("producer", "artifact", "digest")):
        raise ValueError("changed artifact")
    chain = snapshot(pr)
    receipt = fingerprint([chain, values, env["GITHUB_RUN_ID"], env["GITHUB_SHA"]])
    if env["STAGE"] not in ("release", "main"):
        raise ValueError("invalid stage")
    main = env["STAGE"] == "main"
    if main and env["RELEASE_RECEIPT"] != receipt:
        raise ValueError("Release receipt mismatch")
    path, = Path(env["INCOMING"]).iterdir()
    env.pop("GH_TOKEN", None)
    simulate(pr, dict(EXPECTED=values["digest"], EXECUTOR=values["executor"]), path, origin,
             pr["head"]["sha"], env["GITHUB_SHA"] if main else None)
    print("Resumed", env["STAGE"], chain, origin, values["producer"], values["artifact"], values["digest"], receipt)
    if not main:
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("receipt=" + receipt, file=output)


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if "STAGE" in os.environ:
        resume(event["pull_request"], os.environ)
    else:
        selection = choose(event, os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            for key, value in selection.items():
                print(f"{key}={value}", file=out)
