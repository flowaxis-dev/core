"""Read-only promotion on compatible protected pushes. Never execute a PR checkout."""
import json
import os
from pathlib import Path
import re
from subprocess import check_output
import time
from urllib.parse import quote

from offline.hosted_zip import PROJECT, REPO
from offline.resume_zip import live_tip, previous_origin, snapshot
from offline.revision_promotion import INPUTS, ROOT, git, qualified, simulate
from offline.stacked_zip import FEATURE, pull
from tools.gate import RELEASE
from tools.provenance import fingerprint


def advance(event, env):
    ref, before, after = event["ref"], event["before"], event["after"]
    branch = ref.removeprefix("refs/heads/")
    if (env["GITHUB_EVENT_NAME"] != "push" or env["GITHUB_REPOSITORY"] != PROJECT
            or event["repository"]["id"] != REPO or env["GITHUB_RUN_ATTEMPT"] != "1"
            or env["GITHUB_REF_PROTECTED"] != "true" or ref != env["GITHUB_REF"]
            or ref != "refs/heads/" + branch or not (branch == "main" or RELEASE.fullmatch(branch))
            or any(event[k] is not False for k in ("created", "deleted", "forced"))
            or before == after or after != env["GITHUB_SHA"]
            or any(not re.fullmatch("[0-9a-f]{40}", sha) or sha == "0"*40 for sha in (before, after))):
        raise ValueError("expected an existing protected branch advance")
    if (git("rev-parse", "HEAD") != after or git("merge-base", before, after) != before
            or git("log", "-1", "--full-history", "--format=%H", before + ".." + after, "--", *INPUTS)):
        raise ValueError("non-forward push or changed delivery inputs")
    return branch


def activity(branch, tip):
    """Read the ref update independently of Actions runs and their logs."""
    ref = "refs/heads/" + branch
    url = f"repos/{PROJECT}/activity?ref={quote(ref, safe='')}&direction=desc&per_page=1"
    for delay in (0, 2, 4, 8):
        if delay:
            time.sleep(delay)
        rows = json.loads(check_output(["gh", "api", url], timeout=30))
        if not rows or rows[0]["after"] != tip:
            continue
        row, = rows
        if (row["ref"] != ref or row["activity_type"] not in ("push", "pr_merge", "merge_queue_merge")
                or type(row["id"]) is not int or row["id"] <= 0
                or not re.fullmatch("[0-9a-f]{40}", row["before"])
                or row["before"] in (tip, "0"*40)):
            raise ValueError("invalid protected activity")
        # UTC seconds and a deterministic tie-break for simultaneous updates.
        stamp = time.strptime(row["timestamp"], "%Y-%m-%dT%H:%M:%SZ")
        return (stamp[:6], row["id"], row["before"])
    raise ValueError("missing current protected activity")


def owner(tips, base, branch, before):
    # The original fork has not advanced and cannot own this pair.
    updates = {name: activity(name, tip) for name, tip in tips.items() if tip != base}
    if (branch not in updates or updates[branch][2] != before
            or len({row[1] for row in updates.values()}) != len(updates)):
        raise ValueError("inconsistent protected updates")
    return max(updates, key=updates.get), updates


def select(event, env):
    branch = advance(event, env)
    pr = pull(FEATURE)
    target, head = pr["base"]["ref"], pr["head"]["sha"]
    if not RELEASE.fullmatch(target) or branch not in (target, "main"):
        raise ValueError("wrong release line")
    tips = {name: live_tip(name) for name in (target, "main")}
    if tips[branch] != event["after"]:
        raise ValueError("superseded push")
    receiver = int(env["GITHUB_RUN_ID"])
    origin = previous_origin(pr, head, receiver)
    # The immutable candidate keeps the original base even when the PR API moves.
    base = git("merge-base", origin, tips[target])
    reported = pr["base"]["sha"]
    if (base == origin or git("merge-base", base, reported) != base
            or git("merge-base", reported, tips[target]) != reported
            or git("merge-base", origin, head) != origin
            or git("log", "-1", "--full-history", "--format=%H", origin + ".." + head, "--", *INPUTS)
            or git("diff", "--name-only", origin, event["after"], "--", *INPUTS)):
        raise ValueError("incompatible base or unqualified delivery inputs")
    # A peer push has no before SHA in this event. Inspect both paths from
    # the verified fork, including intermediate changes that were reverted.
    for tip in tips.values():
        if (git("merge-base", base, tip) != base
                or git("log", "-1", "--full-history", "--format=%H", base + ".." + tip, "--", *INPUTS)):
            raise ValueError("incompatible protected history")
    chain = snapshot(pr, protected=(base, tips[target]))
    values = qualified(pr, origin, receiver, historical_base=base)
    selected, updates = owner(tips, base, branch, event["before"])
    if any(live_tip(name) != tip for name, tip in tips.items()):
        raise ValueError("protected tips moved during selection")
    receipt = fingerprint([branch, event["before"], tips, updates, chain, origin, values, receiver])
    # The two pushes differ in ref, range and run ID, but promote the same ZIP and tips.
    delivery = fingerprint([PROJECT, tips, origin, values])
    return pr, dict(values, origin=origin, receipt=receipt, delivery=delivery, owner=selected,
                    release=tips[target], main=tips["main"])


def run(event, env):
    pr, values = select(event, env)
    if event["ref"] != "refs/heads/" + values["owner"]:
        if "STAGE" in env:
            raise ValueError("only the selected push can promote")
        print("Suppressed peer push", env["GITHUB_RUN_ID"], values["delivery"], values["owner"])
        return
    if "STAGE" not in env:
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("promote=true", file=out)
            for key in ("producer", "artifact", "receipt"):
                print(f"{key}={values[key]}", file=out)
        return
    stage = env["STAGE"]
    if stage not in ("release", "main") or env["RECEIPT"] != values["receipt"]:
        raise ValueError("protected snapshot changed")
    path, = Path(env["INCOMING"]).iterdir()
    env.pop("GH_TOKEN", None)
    # Keep the claim on ambiguous failure. Never replay a stage in the same workspace.
    claim = Path(env["RUNNER_TEMP"]) / f"protected-{values['delivery']}-{stage}"
    claim.touch(exist_ok=False)
    simulate(pr, dict(EXPECTED=values["digest"], EXECUTOR=values["executor"]), path,
             values["origin"], values["release"], values["main"] if stage == "main" else None,
             tree=":" + ROOT.as_posix())
    if stage == "release":
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("receipt=" + values["receipt"], file=out)
    else:
        print("Protected completion", env["GITHUB_RUN_ID"], values["delivery"])
    print("Protected rehearsal", stage, event["ref"], event["after"], values)


if __name__ == "__main__":
    run(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), os.environ)
