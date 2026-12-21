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


def merged(branch):
    """Return the merged foundation PR once no draft remains, else None for the draft profile."""
    owner_name = PROJECT.split("/")[0]
    rows = json.loads(check_output(
        ["gh", "api", f"repos/{PROJECT}/pulls?state=all&head={owner_name}:{branch}&per_page=100"], timeout=30))
    if any(row["state"] == "open" for row in rows):
        return None
    pr, = [row for row in rows if row["merged_at"]]
    if (pr["state"] != "closed" or pr["draft"] is not False or pr["head"]["ref"] != branch
            or not RELEASE.fullmatch(pr["base"]["ref"])
            or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", pr["merged_at"])
            or any(pr[k]["repo"]["id"] != REPO or not re.fullmatch("[0-9a-f]{40}", pr[k]["sha"])
                   for k in ("head", "base"))
            or not re.fullmatch("[0-9a-f]{40}", pr["merge_commit_sha"] or "")):
        raise ValueError("merged foundation required")
    return pr


def integrated(event, env, branch, pr):
    """After the foundation merge both protected tips must carry its exact, unchanged inputs."""
    target, head, fork, merge = pr["base"]["ref"], pr["head"]["sha"], pr["base"]["sha"], pr["merge_commit_sha"]
    if branch not in (target, "main"):
        raise ValueError("wrong release line")
    tips = {name: live_tip(name) for name in (target, "main")}
    if tips[branch] != event["after"]:
        raise ValueError("superseded push")
    # The reviewed head and its historical base are the exact merge parents on the release line.
    if (git("show", "-s", "--format=%P", merge).split() != [fork, head]
            or merge not in git("rev-list", "--first-parent", tips[target]).split()):
        raise ValueError("unexpected foundation merge")
    receiver = int(env["GITHUB_RUN_ID"])
    origin = previous_origin(pr, head, receiver)
    if (git("merge-base", origin, head) != origin
            or git("log", "-1", "--full-history", "--format=%H", origin + ".." + head, "--", *INPUTS)
            or git("diff", "--name-only", origin, merge, "--", *INPUTS)):
        raise ValueError("unqualified delivery inputs")
    # Inspect every path from the merge, including intermediate changes that were reverted.
    for tip in tips.values():
        if (git("merge-base", merge, tip) != merge
                or git("log", "-1", "--full-history", "--format=%H", merge + ".." + tip, "--", *INPUTS)):
            raise ValueError("incompatible protected history")
    values = qualified(pr, origin, receiver, historical_base=fork)
    selected, updates = owner(tips, merge, branch, event["before"])
    if any(live_tip(name) != tip for name, tip in tips.items()):
        raise ValueError("protected tips moved during selection")
    chain = [(pr["number"], fork, head, merge)]
    receipt = fingerprint([branch, event["before"], tips, updates, chain, origin, values, receiver])
    delivery = fingerprint([PROJECT, tips, origin, values])
    return pr, dict(values, origin=origin, receipt=receipt, delivery=delivery, owner=selected,
                    release=tips[target], main=tips["main"])


def select(event, env):
    branch = advance(event, env)
    foundation = merged(FEATURE)
    if foundation is not None:
        return integrated(event, env, branch, foundation)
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


def expected_effect(pr, values):
    # A fresh offline Lambda starts at version one for each isolated delivery.
    tag = "v" + RELEASE.fullmatch(pr["base"]["ref"])[1]
    return dict(function="example-api-prod", alias=1, versions=1, digest=values["digest"],
                tag=tag, revision=values["main"])


def verify_effect(state, event_key, pr, values):
    expected = dict(event=event_key, delivery=values["delivery"], effect=expected_effect(pr, values))
    if fingerprint(state) != fingerprint(expected):
        raise ValueError("unexpected simulated destination")


def run(event, env):
    pr, values = select(event, env)
    if event["ref"] != "refs/heads/" + values["owner"]:
        if "STAGE" in env:
            raise ValueError("only the selected push can promote")
        print("Suppressed peer push", env["GITHUB_RUN_ID"], values["delivery"], values["owner"])
        return
    stage = env.get("STAGE")
    if "STAGE" in env and (stage not in ("release", "main") or env["RECEIPT"] != values["receipt"]):
        raise ValueError("protected snapshot changed")
    target = Path(env.get("MOCK_TARGET") or env["RUNNER_TEMP"])
    event_key = fingerprint([REPO, event["ref"], event["before"], event["after"]])
    active = target / (event_key + ".json")
    pending = target / (event_key + ".claim")
    if "STAGE" not in env:
        if active.is_file():
            verify_effect(json.loads(active.read_bytes()), event_key, pr, values)
            print("Confirmed existing promotion", values["delivery"], values["artifact"], values["digest"])
            return
        if pending.exists() or env.get("CONFIRM_ONLY"):
            raise ValueError("unconfirmed simulated destination")
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("promote=true", file=out)
            for key in ("producer", "artifact", "receipt"):
                print(f"{key}={values[key]}", file=out)
        return
    if env.get("CONFIRM_ONLY"):
        raise ValueError("readback cannot execute a stage")
    path, = Path(env["INCOMING"]).iterdir()
    env.pop("GH_TOKEN", None)
    # Keep the claim on ambiguous failure. Never replay a stage in the same workspace.
    claim = Path(env["RUNNER_TEMP"]) / f"protected-{values['delivery']}-{stage}"
    claim.touch(exist_ok=False)
    if stage == "main":
        # Reserve before the effect. A crash before readback must never authorize a retry.
        pending.touch(exist_ok=False)
        if active.exists():
            raise ValueError("destination already populated")
    effect = simulate(pr, dict(EXPECTED=values["digest"], EXECUTOR=values["executor"]), path,
                      values["origin"], values["release"], values["main"] if stage == "main" else None,
                      tree=":" + ROOT.as_posix())
    if stage == "release":
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("receipt=" + values["receipt"], file=out)
    else:
        state = dict(event=event_key, delivery=values["delivery"], effect=effect)
        verify_effect(state, event_key, pr, values)
        with active.open("x", encoding="utf-8") as out:
            json.dump(state, out, separators=(",", ":"))
            out.flush()
            os.fsync(out.fileno())
        print("Protected completion", env["GITHUB_RUN_ID"], values["delivery"])
    print("Protected rehearsal", stage, event["ref"], event["after"], values)


if __name__ == "__main__":
    run(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), os.environ)
