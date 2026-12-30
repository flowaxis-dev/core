import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote

import yaml

from tools import release_flow
from tools.release_flow import Refused, Repository, advance

ROOT = Path(__file__).resolve().parents[1]


class GitHub:
    """Branches with their commits, tags and pull requests, behind the requests that the tool makes."""

    def __init__(self, tags=(), **branches):
        self.branches = {"main": {0}, **{name.replace("__", "/").replace("_", "."): set(commits) for name, commits in branches.items()}}
        self.tags, self.pulls, self.refuse, self.pipeline = list(tags), [], "", None
        self.draft_release, self.drafts = False, True

    def app(self, *arguments):
        """A request with the token of the GitHub App."""
        return self(*arguments, app=True)

    def __call__(self, *arguments, app=False):
        path = unquote(next(a for a in arguments if a.startswith("repos/"))).removeprefix("repos/acme/api/")
        fields = dict(a.split("=", 1) for a in arguments if "=" in a and not a.startswith("repos/"))
        # The App writes pull requests and nothing else. GITHUB_TOKEN creates the branch, which then starts no workflow.
        assert app == (arguments[0] == "-X" and path != "git/refs"), arguments
        if arguments[0] == "-X" and path == "git/refs":
            name = fields["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                raise Refused("Reference already exists")
            self.branches[name] = set(self.branches["main"])
            return "{}"
        if arguments[0] == "-X":
            if self.refuse:
                raise Refused(self.refuse)
            if path.startswith("pulls/"):
                pull = self.pulls[int(path.removeprefix("pulls/")) - 1]
                if any(p is not pull and p.get("state") != "closed" and (p["head"], p["base"]) == (pull["head"], fields.get("base")) for p in self.pulls):
                    raise Refused("A pull request already exists")
                pull.update(fields)
                return "{}"
            if "draft" in fields:
                # Only -F sends a boolean. With -f GitHub would receive text.
                assert arguments[arguments.index("draft=true") - 1] == "-F", arguments
                if not self.drafts:
                    raise Refused("GitHub refused the request: gh: Draft pull requests are not supported in this repository. (HTTP 422)")
            self.pulls.append(fields)
            return json.dumps({"number": len(self.pulls)})
        if path.startswith("compare/"):
            base, head = path.removeprefix("compare/").split("...")
            if not {base, head} <= set(self.branches):
                raise Refused("GitHub refused the request: gh: Not Found (HTTP 404)")
            return json.dumps({"ahead_by": len(self.branches[head] - self.branches[base])})
        if path.startswith("pulls?"):
            head = path.partition("head=acme:")[2]
            return json.dumps([{"number": n, "base": {"ref": p["base"]}, "body": p.get("body")} for n, p in enumerate(self.pulls, 1)
                               if p["head"] == head and p.get("state") != "closed"])
        if path.startswith("contents/pipeline.yaml?ref="):
            if self.pipeline is None:
                raise Refused("GitHub refused the request: gh: Not Found (HTTP 404)")
            return json.dumps({"content": base64.encodebytes(self.pipeline).decode()})
        if path == "git/ref/heads/main":
            return json.dumps({"object": {"sha": "a" * 40}})
        names = self.tags if path.endswith("tags/v") else [b for b in self.branches if b.startswith(path.partition("heads/")[2])]
        return "".join(f"refs/{'tags' if path.endswith('tags/v') else 'heads'}/{name}\n" for name in names)

    def push(self, branch, message="feat: add price\n\nmore", **changes):
        return advance({"ref": "refs/heads/" + branch, "head_commit": {"message": message}, **changes},
                       Repository("acme/api", self, self.app, self.draft_release))

    def open(self, branch, repo=1, user="someone"):
        """A person opens a pull request into main."""
        self.pulls.append({"head": branch, "base": "main", "title": "by hand", "body": "why"})
        return self.opened(branch, repo, user)

    def opened(self, branch, repo=1, user="someone"):
        pull = {"user": {"login": user}, "head": {"ref": branch, "repo": {"id": repo}}, "base": {"ref": "main", "repo": {"id": 1}}}
        return advance({"action": "opened", "pull_request": pull}, Repository("acme/api", self, self.app))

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

    def test_only_the_release_opens_as_a_draft_and_only_when_asked(self):
        for asked in (False, True):
            github = GitHub(["v1.1.0"], feature__x={0, 1})
            github.draft_release = asked
            github.push("feature/x")
            github.branches["release/1.2.0"] |= {1}
            self.assertEqual(github.push("release/1.2.0"), f"Opened {'draft ' if asked else ''}pull request #2, release/1.2.0 into main")
            self.assertEqual([p.get("draft") for p in github.pulls], [None, "true" if asked else None])
            self.assertEqual("mark it as ready for review" in github.pulls[1]["body"], asked)
            # A draft is open, so the next merge into the release opens no second one and leaves its state to the person.
            self.assertIn("already has pull request #2 into main", github.push("release/1.2.0"))
            self.assertEqual(len(github.pulls), 2)

    def test_a_plan_without_drafts_still_gets_the_pull_request(self):
        github = GitHub(["v1.1.0"], release__1_2_0={0, 1})
        github.draft_release, github.drafts = True, False
        self.assertEqual(github.push("release/1.2.0"), "Opened pull request #1, release/1.2.0 into main. "
                                                       "It is not a draft, because the plan of this repository has none")
        self.assertEqual((len(github.pulls), "draft" in github.pulls[0], "draft" in github.pulls[0]["body"]), (1, False, False))
        # Any other refusal is still an error.
        github = GitHub(["v1.1.0"], release__1_2_0={0, 1})
        github.draft_release, github.refuse = True, "GitHub refused the request: gh: Validation Failed (HTTP 422)"
        with self.assertRaisesRegex(Refused, "Validation Failed"):
            github.push("release/1.2.0")
        self.assertEqual(github.pulls, [])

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

    def test_an_old_run_of_a_deleted_branch_opens_nothing(self):
        github = GitHub(["v1.1.0"], feature__gone_2={0, 1})
        self.assertEqual(github.push("feature/gone"), "feature/gone does not exist anymore, so there is nothing to open")
        self.assertEqual((github.pulls, len(github.branches)), ([], 2))
        # Another 404 is still an error.
        del github.branches["main"]
        github.branches["feature/x"] = {0, 1}
        with self.assertRaisesRegex(Refused, "HTTP 404"):
            github.push("feature/x")

    def test_the_commit_message_stays_one_short_title(self):
        github = GitHub(feature__x={0, 1})
        github.push("feature/x", "@file $(id) " + "x" * 300 + "\nsecond")
        self.assertEqual(github.pulls[0]["title"], ("@file $(id) " + "x" * 300)[:120])

    def test_a_refusal_says_which_setting_is_missing(self):
        github = GitHub(feature__x={0, 1})
        github.refuse = "GitHub refused the request: gh: Resource not accessible by integration (HTTP 403)"
        with self.assertRaisesRegex(Refused, "GitHub App of the flow the permission Pull requests write"):
            github.push("feature/x")

    def test_the_app_never_falls_back_to_the_token_of_the_run(self):
        self.assertIs(Repository("acme/api").write_pull, release_flow.as_app)
        with patch.object(release_flow, "api") as call:
            for environment in ({"GH_TOKEN": "run"}, {"GH_TOKEN": "run", "APP_TOKEN": ""}):
                with patch.dict(os.environ, environment, clear=True), self.assertRaisesRegex(Refused, "GitHub App is missing"):
                    release_flow.as_app("x")
            call.assert_not_called()
            with patch.dict(os.environ, {"GH_TOKEN": "run", "APP_TOKEN": "app"}, clear=True):
                release_flow.as_app("x")
            call.assert_called_once_with("x", token="app")

    def test_the_environment_asks_for_the_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "event").write_text("{}")
            for value, expected in (({}, False), ({"DRAFT_RELEASE": "false"}, False), ({"DRAFT_RELEASE": ""}, False), ({"DRAFT_RELEASE": "true"}, True)):
                env = {"GITHUB_REPOSITORY": "x/y", "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary"), **value}
                with patch.dict(os.environ, env), patch.object(release_flow, "advance", return_value="done") as call, patch("builtins.print"):
                    if not value:
                        os.environ.pop("DRAFT_RELEASE", None)
                    release_flow.main()
                self.assertIs(call.call_args[0][1].draft_release, expected)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "event").write_text(json.dumps({"ref": "refs/heads/other"}))
            env = {**os.environ, "GITHUB_REPOSITORY": "x/y", "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
            done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/release_flow.py")], env=env, capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr, "other is not" in done.stdout), (0, "", True))


class SandboxTests(unittest.TestCase):
    """The example has an active sandbox."""

    def setUp(self):
        self.on = (ROOT / "examples/delivery/pipeline.yaml").read_bytes()
        self.off = self.on.replace(b"enabled: true", b"enabled: false")
        self.assertNotEqual(self.on, self.off)

    def github(self, pipeline, tags=("v1.1.0",), **branches):
        github = GitHub(tags, **branches)
        github.pipeline = pipeline
        return github

    def test_active_creates_the_release_for_every_working_branch(self):
        for branch in ("feature/x", "feat/x", "dev/x", "chore/x", "claude/x"):
            github = self.github(self.on)
            github.branches[branch] = {0, 1}
            github.push(branch)
            self.assertEqual(github.routes()[0][:2], (branch, "release/1.2.0"))

    def test_inactive_goes_into_main_without_a_release(self):
        github = self.github(self.off, feature__x={0, 1})
        self.assertEqual(github.push("feature/x"), "Opened pull request #1, feature/x into main")
        self.assertIn("already has pull request #1 into main", github.push("feature/x"))
        self.assertEqual(sorted(github.branches), ["feature/x", "main"])

    def test_v1_reads_hom(self):
        raw = (ROOT / "examples/aws-lambda/pipeline.yaml").read_bytes()
        self.assertIs(Repository("acme/api", self.github(raw)).sandbox("feature/x"), False)

    def test_invalid_creates_nothing_and_is_not_quoted(self):
        github = self.github(b"secret: value", feature__x={0, 1})
        with self.assertRaisesRegex(Refused, "^pipeline.yaml is invalid, so no release or pull request was created$"):
            github.push("feature/x")
        self.assertEqual((github.pulls, sorted(github.branches)), ([], ["feature/x", "main"]))

    def test_another_refusal_is_not_a_missing_file(self):
        def refuse(*_):
            raise Refused("GitHub refused the request: gh: Server Error (HTTP 500)")
        with self.assertRaisesRegex(Refused, "HTTP 500"):
            Repository("acme/api", refuse).sandbox("feature/x")

    def test_active_redirects_a_pull_request_into_main(self):
        github = self.github(self.on, claude__x={0, 1})
        self.assertIn("#1 of claude/x now goes into release/1.2.0 instead of main", github.open("claude/x"))
        self.assertEqual(github.routes(), [("claude/x", "release/1.2.0", "by hand")])
        # A pull request from before this version is redirected by the next push.
        github = self.github(self.on, claude__x={0, 1})
        github.pulls.append({"head": "claude/x", "base": "main", "title": "by hand"})
        github.push("claude/x")
        self.assertEqual(github.routes(), [("claude/x", "release/1.2.0", "by hand")])

    def test_the_pull_request_of_the_flow_gives_way_to_the_one_of_a_person(self):
        github = self.github(self.on, claude__x={0, 1})
        github.push("claude/x")
        self.assertIn("Closed #1", github.open("claude/x"))
        self.assertEqual([(p["base"], p.get("state")) for p in github.pulls], [("release/1.2.0", "closed"), ("release/1.2.0", None)])

    def test_two_pull_requests_of_people_stay(self):
        github = self.github(self.on, release__1_2_0={0}, claude__x={0, 1})
        github.pulls.append({"head": "claude/x", "base": "release/1.2.0", "title": "by hand", "body": None})
        self.assertIn("Close one of them", github.open("claude/x"))
        self.assertEqual([p["base"] for p in github.pulls], ["release/1.2.0", "main"])

    def test_what_is_never_redirected(self):
        for pipeline, branch, repo in ((self.off, "claude/x", 1), (None, "claude/x", 1), (self.on, "claude/x", 2), (self.on, "release/1.2.0", 1), (self.on, "other", 1)):
            github = self.github(pipeline)
            github.branches[branch] = {0, 1}
            before = set(github.branches)
            github.open(branch, repo)
            self.assertEqual(([p["base"] for p in github.pulls], set(github.branches)), (["main"], before))

    def test_a_pull_request_closed_meanwhile_is_not_opened_again(self):
        github = self.github(self.on, claude__x={0, 1})
        self.assertIn("not open anymore", github.opened("claude/x"))
        self.assertEqual((github.pulls, sorted(github.branches)), ([], ["claude/x", "main"]))


class DependabotTests(unittest.TestCase):
    BRANCH, BOT = "dependabot/github_actions/flowaxis-1a2b", "dependabot[bot]"

    def setUp(self):
        self.on = (ROOT / "examples/delivery/pipeline.yaml").read_bytes()

    def github(self, pipeline):
        github = GitHub(["v1.1.0"])
        github.branches[self.BRANCH] = {0, 1}
        github.pipeline = pipeline
        return github

    def test_its_pull_request_goes_through_the_release(self):
        # None is a library, where main also takes only a release.
        for pipeline in (self.on, None):
            github = self.github(pipeline)
            self.assertIn("now goes into release/1.2.0 instead of main", github.open(self.BRANCH, user=self.BOT))
            self.assertEqual(github.routes(), [(self.BRANCH, "release/1.2.0", "by hand")])

    def test_an_inactive_sandbox_keeps_main(self):
        github = self.github(self.on.replace(b"enabled: true", b"enabled: false"))
        github.open(self.BRANCH, user=self.BOT)
        self.assertEqual((github.routes()[0][1], "release/1.2.0" in github.branches), ("main", False))

    def test_the_branch_of_a_person_or_a_fork_stays(self):
        for user, repo in (("someone", 1), ("dependabot", 1), (self.BOT, 2)):
            github = self.github(self.on)
            github.open(self.BRANCH, repo, user)
            self.assertEqual((github.routes()[0][1], "release/1.2.0" in github.branches), ("main", False), user)

    def test_a_push_opens_nothing(self):
        github = self.github(self.on)
        self.assertIn("Dependabot opens", github.push(self.BRANCH))
        self.assertEqual((github.pulls, "release/1.2.0" in github.branches), ([], False))

    def test_the_example_checks_the_workflows(self):
        example = yaml.safe_load((ROOT / "examples/delivery/dependabot.yml").read_text())
        self.assertEqual(example["version"], 2)
        (update,) = example["updates"]
        self.assertEqual((update["package-ecosystem"], update["directory"]), ("github-actions", "/"))
        # A fixed release branch would go stale, and another separator would leave dependabot/**.
        self.assertFalse({"target-branch", "pull-request-branch-name"} & set(update))
        self.assertEqual(update["groups"]["flowaxis"], {"patterns": ["flowaxis-dev/*"], "update-types": ["minor", "patch"]})


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.flow, self.own, self.example = (yaml.safe_load((ROOT / path).read_text()) for path in
            (".github/workflows/flow.yml", ".github/workflows/release-flow.yml", "examples/delivery/release-flow.yml"))

    def test_least_permissions_and_no_code_of_the_caller(self):
        self.assertEqual(self.flow["permissions"], {})
        jobs = self.flow["jobs"]
        self.assertEqual(jobs["pull-request"]["permissions"], {"contents": "write", "pull-requests": "read"})
        self.assertEqual(jobs["tag"]["permissions"], {"contents": "write"})
        for name, job in jobs.items():
            checkout, *setup, run = job["steps"][3 if name == "pull-request" else 0:]
            self.assertRegex(checkout["uses"], r"^actions/checkout@[0-9a-f]{40}$")
            self.assertEqual(checkout["with"], {"repository": "${{ job.workflow_repository }}", "ref": "${{ job.workflow_sha }}", "persist-credentials": False})
            for step in setup:
                self.assertRegex((step.get("uses") or step["run"]).strip(), r"^actions/setup-python@[0-9a-f]{40}$|--require-hashes -r ci-linux-py312\.lock$")
            self.assertTrue((ROOT / re.fullmatch(r"python3? -B (\S+)", run["run"])[1]).is_file())

    def test_only_the_push_that_can_open_a_pull_request_starts_a_runner(self):
        self.assertEqual(self.flow[True]["workflow_call"]["inputs"]["every-push"], {
            "description": self.flow[True]["workflow_call"]["inputs"]["every-push"]["description"], "type": "boolean", "default": False})
        draft = self.flow[True]["workflow_call"]["inputs"]["draft-release"]
        self.assertEqual((draft["type"], draft["default"]), ("boolean", False))
        condition = " ".join(self.flow["jobs"]["pull-request"]["if"].split())
        push, pull = condition.split(" || (github.event_name == 'pull_request'")
        self.assertEqual(push, "(github.event_name == 'push' && !github.event.deleted && (inputs.every-push || "
                               "github.event.created || startsWith(github.ref, 'refs/heads/release/')))")
        # A new pull request of the same repository. One of a release into main, which the App opens, has nothing to do.
        self.assertEqual(pull, " && github.event.action != 'closed' && github.event.pull_request.head.repo.id == github.repository_id && "
                               "!startsWith(github.head_ref, 'release/'))")
        self.assertNotIn("created", self.flow["jobs"]["tag"]["if"])
        for caller in (self.own, self.example):
            self.assertEqual(caller["jobs"]["flow"]["with"], {"app-client-id": "${{ vars.FLOW_APP_CLIENT_ID }}"})
            self.assertEqual(caller["jobs"]["flow"]["secrets"], {"FLOW_APP_PRIVATE_KEY": "${{ secrets.FLOW_APP_PRIVATE_KEY }}"})

    def test_the_pull_requests_need_the_app_and_the_tag_does_not(self):
        jobs = self.flow["jobs"]
        require, token, refused, *_, run = jobs["pull-request"]["steps"]
        self.assertEqual(require["env"], {"CLIENT_ID": "${{ inputs.app-client-id }}", "PRIVATE_KEY": "${{ secrets.FLOW_APP_PRIVATE_KEY }}"})
        self.assertRegex(token["uses"], r"^actions/create-github-app-token@[0-9a-f]{40}$")
        # Only the repository of the run, and only what the pull requests need.
        self.assertEqual(token["with"], {"client-id": "${{ inputs.app-client-id }}", "private-key": "${{ secrets.FLOW_APP_PRIVATE_KEY }}",
                                         "permission-contents": "read", "permission-pull-requests": "write"})
        self.assertEqual(refused["if"], "failure() && steps.app.outcome == 'failure'")
        self.assertEqual(run["env"], {"GH_TOKEN": "${{ github.token }}", "APP_TOKEN": "${{ steps.app.outputs.token }}",
                                      "DRAFT_RELEASE": "${{ inputs.draft-release }}"})
        # The tag must not stop because of the App, so neither value is required by the call.
        call = self.flow[True]["workflow_call"]
        self.assertEqual((call["inputs"]["app-client-id"]["default"], call["secrets"]["FLOW_APP_PRIVATE_KEY"]["required"]), ("", False))
        self.assertNotIn("app", json.dumps(jobs["tag"]).lower().replace("app-", ""))

    def test_a_missing_app_is_named(self):
        script = self.flow["jobs"]["pull-request"]["steps"][0]["run"]
        for client, key, actor, words, code in (
                ("", "", "someone", "Missing the variable FLOW_APP_CLIENT_ID and the secret FLOW_APP_PRIVATE_KEY. No", 1),
                ("Iv1", "", "someone", "Missing the secret FLOW_APP_PRIVATE_KEY. No", 1),
                ("", "hidden", "someone", "Missing the variable FLOW_APP_CLIENT_ID. No", 1),
                ("Iv1", "", "dependabot[bot]", "Missing the secret FLOW_APP_PRIVATE_KEY (Dependabot reads only Dependabot secrets", 1),
                ("Iv1", "hidden", "someone", "", 0)):
            with self.subTest(words=words):
                done = subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, env={
                    "PATH": os.environ["PATH"], "CLIENT_ID": client, "PRIVATE_KEY": key, "GITHUB_ACTOR": actor})
                self.assertEqual((done.returncode, done.stderr, words in done.stdout, bool(done.stdout)), (code, "", True, bool(code)))
                self.assertNotIn("hidden", done.stdout)

    def test_core_and_consumers_call_it_the_same_way(self):
        self.assertRegex(self.example["jobs"]["flow"].pop("uses"), r"^flowaxis-dev/core/\.github/workflows/flow\.yml@v[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(self.own["jobs"]["flow"].pop("uses"), "./.github/workflows/flow.yml")
        self.assertEqual(self.own, self.example)
        self.assertEqual(self.own[True]["pull_request"], {"types": ["opened", "reopened", "closed"], "branches": ["main"]})


if __name__ == "__main__":
    unittest.main()
