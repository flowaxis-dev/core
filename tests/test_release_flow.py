import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

import yaml

from tools.release_flow import Refused, Repository, advance

ROOT = Path(__file__).resolve().parents[1]


class GitHub:
    """Branches with their commits, tags and pull requests, behind the requests that the tool makes."""

    def __init__(self, tags=(), **branches):
        self.branches = {"main": {0}, **{name.replace("__", "/").replace("_", "."): set(commits) for name, commits in branches.items()}}
        self.tags, self.pulls, self.refuse = list(tags), [], ""

    def __call__(self, *arguments):
        path = unquote(next(a for a in arguments if a.startswith("repos/"))).removeprefix("repos/acme/api/")
        fields = dict(a.split("=", 1) for a in arguments if "=" in a and not a.startswith("repos/"))
        if arguments[0] == "-X" and path == "git/refs":
            name = fields["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                raise Refused("Reference already exists")
            self.branches[name] = set(self.branches["main"])
            return "{}"
        if arguments[0] == "-X":
            if self.refuse:
                raise Refused(self.refuse)
            self.pulls.append(fields)
            return json.dumps({"number": len(self.pulls)})
        if path.startswith("compare/"):
            base, head = path.removeprefix("compare/").split("...")
            return json.dumps({"ahead_by": len(self.branches[head] - self.branches[base])})
        if path.startswith("pulls?"):
            head = path.partition("head=acme:")[2]
            return json.dumps([{"number": n, "base": {"ref": p["base"]}} for n, p in enumerate(self.pulls, 1) if p["head"] == head])
        if path == "git/ref/heads/main":
            return json.dumps({"object": {"sha": "a" * 40}})
        names = self.tags if path.endswith("tags/v") else [b for b in self.branches if b.startswith("release/")]
        return "".join(f"refs/{'tags' if path.endswith('tags/v') else 'heads'}/{name}\n" for name in names)

    def push(self, branch, message="feat: add price\n\nmore", **changes):
        return advance({"ref": "refs/heads/" + branch, "head_commit": {"message": message}, **changes}, Repository("acme/api", self))

    def routes(self):
        return [(p["head"], p["base"], p["title"]) for p in self.pulls]


class FlowTests(unittest.TestCase):
    def test_feature_release_main(self):
        github = GitHub(["v1.1.0"], feature__price={0, 1})
        self.assertEqual(github.push("feature/price"), "Opened pull request #1, feature/price into release/1.2.0")
        self.assertIn("already has pull request #1", github.push("feature/price"))
        github.branches["release/1.2.0"] |= {1}
        self.assertEqual(github.push("release/1.2.0"), "Opened pull request #2, release/1.2.0 into main")
        self.assertEqual(github.routes(), [("feature/price", "release/1.2.0", "feat: add price"), ("release/1.2.0", "main", "release: v1.2.0")])
        # After the merge and the tag, the next feature starts the next version.
        github.branches["main"] |= {1}
        github.tags.append("v1.2.0")
        github.branches["feature/next"] = {0, 1, 2}
        github.push("feature/next")
        self.assertEqual(github.routes()[-1][:2], ("feature/next", "release/1.3.0"))

    def test_the_version_of_a_new_release(self):
        for tags, branch, expected in (([], "feature/x", "0.1.0"), ([], "fix/x", "0.1.0"), (["v1.1.0"], "fix/x", "1.1.1"), (["v1.1.0"], "fix", "1.1.1"),
                                       (["v8", "v8.1.0", "vnext"], "dev/x", "8.2.0"), (["v3"], "feature/x", "3.1.0")):
            github = GitHub(tags)
            github.branches[branch] = {0, 1}
            github.push(branch)
            self.assertEqual(github.pulls[0]["base"], "release/" + expected)

    def test_an_open_release_is_used_and_an_old_one_is_not(self):
        github = GitHub(["v1.1.0"], release__0_1_0={0}, release__2_0_0={0}, release__10_0_0={0}, feature__x={0, 1})
        github.push("feature/x")
        self.assertEqual(github.pulls[0]["base"], "release/2.0.0")
        github.branches["release/0.1.0"] |= {5}
        self.assertIn("not newer", github.push("release/0.1.0"))
        self.assertEqual(len(github.pulls), 1)

    def test_a_branch_with_a_pull_request_starts_no_release(self):
        github = GitHub(["v1.1.0"], release__0_1_0={0}, feature__x={0, 1})
        github.pulls.append({"head": "feature/x", "base": "release/0.1.0", "title": "by hand"})
        self.assertIn("pull request #1 into release/0.1.0", github.push("feature/x"))
        self.assertEqual((len(github.pulls), sorted(github.branches)), (1, ["feature/x", "main", "release/0.1.0"]))

    def test_nothing_to_open(self):
        github = GitHub(["v1.1.0"], feature__empty={0}, other={0, 1}, release__1_2_0={0, 1}, feature__merged={0, 1})
        for branch, changes in (("feature/empty", {}), ("other", {}), ("main", {}), ("feature/gone", {"deleted": True}), ("feature/merged", {})):
            github.push(branch, **changes)
        self.assertEqual(github.pulls, [])
        self.assertNotIn("release/1.3.0", github.branches)

    def test_the_commit_message_stays_one_short_title(self):
        github = GitHub(feature__x={0, 1})
        github.push("feature/x", "@file $(id) " + "x" * 300 + "\nsecond")
        self.assertEqual(github.pulls[0]["title"], ("@file $(id) " + "x" * 300)[:120])

    def test_a_refusal_says_which_setting_is_missing(self):
        github = GitHub(feature__x={0, 1})
        github.refuse = "GitHub Actions is not permitted to create or approve pull requests"
        with self.assertRaisesRegex(Refused, "settings of the organization.*FLOW_TOKEN"):
            github.push("feature/x")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "event").write_text(json.dumps({"ref": "refs/heads/other"}))
            env = {**os.environ, "GITHUB_REPOSITORY": "x/y", "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
            done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/release_flow.py")], env=env, capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr, "other is not" in done.stdout), (0, "", True))


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.flow, self.own, self.example = (yaml.safe_load((ROOT / path).read_text()) for path in
            (".github/workflows/flow.yml", ".github/workflows/release-flow.yml", "examples/delivery/release-flow.yml"))

    def test_least_permissions_and_no_code_of_the_caller(self):
        self.assertEqual(self.flow["permissions"], {})
        jobs = self.flow["jobs"]
        self.assertEqual(jobs["pull-request"]["permissions"], {"contents": "write", "pull-requests": "write"})
        self.assertEqual(jobs["tag"]["permissions"], {"contents": "write"})
        for job in jobs.values():
            checkout, run = job["steps"]
            self.assertRegex(checkout["uses"], r"^actions/checkout@[0-9a-f]{40}$")
            self.assertEqual(checkout["with"], {"repository": "${{ job.workflow_repository }}", "ref": "${{ job.workflow_sha }}", "persist-credentials": False})
            self.assertTrue((ROOT / re.fullmatch(r"python3 -B (\S+)", run["run"])[1]).is_file())

    def test_core_and_consumers_call_it_the_same_way(self):
        self.assertRegex(self.example["jobs"]["flow"].pop("uses"), r"^flowaxis-dev/core/\.github/workflows/flow\.yml@v[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(self.own["jobs"]["flow"].pop("uses"), "./.github/workflows/flow.yml")
        self.assertEqual(self.own, self.example)
        self.assertEqual(self.own[True]["pull_request"], {"types": ["closed"], "branches": ["main"]})


if __name__ == "__main__":
    unittest.main()
