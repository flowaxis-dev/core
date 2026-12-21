"""Read-only promotion on compatible protected pushes. Never execute a PR checkout."""
import json
import os
from pathlib import Path
import re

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
    if any(live_tip(name) != tip for name, tip in tips.items()):
        raise ValueError("protected tips moved during selection")
    receipt = fingerprint([branch, event["before"], tips, chain, origin, values, receiver])
    return pr, dict(values, origin=origin, receipt=receipt, release=tips[target], main=tips["main"])


def run(event, env):
    pr, values = select(event, env)
    if "STAGE" not in env:
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            for key in ("producer", "artifact", "receipt"):
                print(f"{key}={values[key]}", file=out)
        return
    stage = env["STAGE"]
    if stage not in ("release", "main") or env["RECEIPT"] != values["receipt"]:
        raise ValueError("protected snapshot changed")
    path, = Path(env["INCOMING"]).iterdir()
    env.pop("GH_TOKEN", None)
    simulate(pr, dict(EXPECTED=values["digest"], EXECUTOR=values["executor"]), path,
             values["origin"], values["release"], values["main"] if stage == "main" else None,
             tree=":" + ROOT.as_posix())
    if stage == "release":
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("receipt=" + values["receipt"], file=out)
    print("Protected rehearsal", stage, event["ref"], event["after"], values)


if __name__ == "__main__":
    run(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), os.environ)
