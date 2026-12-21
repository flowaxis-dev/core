"""Promote a prior PR's original Lambda ZIP using three real Git revisions, offline."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from offline.hosted_zip import PROJECT, api, evidence, producer
from tools.feature import prepare
from tools.provenance import fingerprint
from tools.validate_zip import validate_zip

ROOT = Path("examples/aws-lambda")
INPUTS = (ROOT.as_posix(), "tools", "contracts", "integration", "ci-linux-py312.lock",
          ".github/workflows/feature.yml", ".github/workflows/check.yml", ".github/actions/simulation")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def lineage(feature, release, main, base):
    if (len({feature, release, main, base}) != 4
            or not all(re.fullmatch("[0-9a-f]{40}", ref) for ref in (feature, release, main, base))):
        raise ValueError("distinct Git revisions required")
    if (git("rev-parse", "HEAD") != main
            or git("show", "-s", "--format=%P", main).split() != [base, release]
            or git("merge-base", feature, release) != feature
            or git("rev-parse", release + "^{tree}") != git("rev-parse", main + "^{tree}")):
        raise ValueError("unrelated revisions or changed Main tree")
    if git("diff", "--name-only", feature, release, "--", *INPUTS):
        raise ValueError("changed Lambda inputs require a new qualification")


def origin(event, env):
    pr = event["pull_request"]
    before, release = event["before"], pr["head"]["sha"]
    # Validate event revisions before passing them to Git. A revert also starts a new cycle.
    lineage(before, release, env["GITHUB_SHA"], pr["base"]["sha"])
    feature = git("log", "-1", "--first-parent", "--format=%H", release, "--", *INPUTS)
    if feature != before:
        lineage(feature, release, env["GITHUB_SHA"], pr["base"]["sha"])
        if git("merge-base", feature, before) != feature:
            raise ValueError("Feature must precede the synchronized head")
    return feature


def previous(event, env):
    pr = event["pull_request"]
    feature = origin(event, env)
    result = qualified(pr, feature, int(env["GITHUB_RUN_ID"]), int(env["CURRENT_RUN"]))
    if result["digest"] != env["CURRENT_DIGEST"] or result["artifact"] == int(env["CURRENT_ARTIFACT"]):
        raise ValueError("incompatible Feature evidence")
    return result


def qualified(pr, feature, receiver, current=None, *, historical_base=None):
    base = historical_base or pr["base"]["sha"]
    # The PR association follows its current head. The producer run keeps its original SHA.
    run = producer(api(f"runs?event=pull_request&head_sha={feature}&per_page=100"),
                   pr, receiver, source_head=feature)
    if not run or run["id"] == current:
        raise ValueError("missing independent Feature run")
    ref, = [w for w in run["referenced_workflows"]
            if w["path"].split("@")[0] == PROJECT + "/.github/workflows/feature.yml"]
    revision = ref["sha"]
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("invalid Feature candidate")
    commit = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{PROJECT}/git/commits/{revision}"], timeout=30))
    if ([p["sha"] for p in commit["parents"]] != [base, feature]
            or commit["tree"]["sha"] != git("rev-parse", feature + "^{tree}")):
        raise ValueError("Feature candidate changed")
    result = evidence(run, pr, revision, ref=feature)
    return dict(result, executor=revision)


def promote(event, env, path):
    simulate(event["pull_request"], env, path, origin(event, env),
             event["pull_request"]["head"]["sha"], env["GITHUB_SHA"])


def simulate(pr, env, path, feature, release, main, *, tree="^{tree}"):
    from plan_mock import MockState
    from tools.promotion_mock import Merge, Promotion

    source = prepare(ROOT, pr["head"]["ref"])
    if path.is_symlink() or not path.is_file() or validate_zip(path, source["arch"]) != env["EXPECTED"]:
        raise ValueError("original ZIP required")
    raw = (ROOT / "pipeline.yaml").read_bytes()
    original = path.read_bytes()
    if sha256(original).hexdigest() != env["EXPECTED"]:
        raise ValueError("ZIP changed before promotion")
    # Synthetic approvals and integration flags never write a Git ref.
    first = Merge(pr["head"]["ref"], pr["base"]["ref"], feature, release,
                  git("rev-parse", release + tree), fingerprint(source["locks"]),
                  "core@" + env["EXECUTOR"], True, False, True, "success")

    def approve(environment, stage, proof):
        return environment in ("hom", "prod") and stage in ("apply", "deploy")

    with tempfile.TemporaryDirectory() as tmp:
        state = MockState(Path(tmp) / "simulation.db")
        try:
            flow = Promotion(state)
            flow.release(first, raw, lambda _: path, approve, 1)
            if main is None:
                return
            second = replace(first, source=first.target, target="main", head=release, revision=main,
                             tree=git("rev-parse", main + tree))
            tag = flow.main(second, raw, lambda _: path, approve, 2, Path(tmp))
            if (flow.tags != {tag: main} or "prod" not in flow.services
                    or any(list(s.publisher.objects.values()) != [original] for s in flow.services.values())):
                raise ValueError("promotion readback mismatch")
            service = flow.services["prod"]
            active = service.versions[service.alias]
            service.readback(service.alias, active)
            print("Simulated promotion", feature, release, main, tag, env["EXPECTED"])
            return dict(function=service.function, alias=service.alias, versions=len(service.versions),
                        digest=active.checksum, tag=tag, revision=flow.tags[tag])
        finally:
            state.close()


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if "ORIGINAL_ZIP" in os.environ:
        promote(event, os.environ, Path(os.environ["ORIGINAL_ZIP"]))
    else:
        values = previous(event, os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for key, value in values.items():
                print(f"{key}={value}", file=output)
