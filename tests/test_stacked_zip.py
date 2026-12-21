import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml
from offline import stacked_zip as stack


def draft(number, base, head, branch):
    def ref(name, sha):
        return dict(ref=name, sha=sha, repo=dict(id=stack.REPO))
    return dict(number=number, draft=True, state="open", base=ref(branch, base),
                head=ref(stack.STAGES.get(branch, stack.FEATURE), head))


class StackTests(unittest.TestCase):
    def setUp(self):
        self.f = draft(1, "a"*40, "b"*40, "release/0.1.0")
        self.r = draft(2, "b"*40, "c"*40, stack.FEATURE)
        self.m = draft(3, "c"*40, "d"*40, self.r["head"]["ref"])
        self.env = dict(GITHUB_REPOSITORY=stack.PROJECT, GITHUB_EVENT_NAME="pull_request",
                        GITHUB_RUN_ATTEMPT="1", GITHUB_RUN_ID="33", GITHUB_SHA="e"*40)

    def select(self):
        parents = "c"*40 + " " + "d"*40
        values = dict(producer=10, artifact=12, digest="9"*64)
        with (patch.object(stack, "pull", side_effect=[self.f, self.r, self.m]),
              patch.object(stack, "git", side_effect=["e"*40, parents, "tree", "tree", "f"*40]),
              patch.object(stack, "link"), patch.object(stack, "qualified", return_value=values),
              patch.object(stack, "receipt") as check):
            result = stack.select(dict(pull_request=self.m), self.env)
            self.assertEqual([c.args[0]["number"] for c in check.call_args_list], [1, 2])
            self.assertTrue(check.call_args.args[-1].endswith("10 12 " + values["digest"]))
            return result

    def test_main_requires_both_upstream_prs(self):
        self.assertEqual(self.select()[0]["artifact"], 12)
        self.m["number"] = 1
        self.assertRaises(ValueError, self.select)

    def test_stale_base_fork_retry_and_moved_branch(self):
        for key, value in (("GITHUB_SHA", "a"*40), ("GITHUB_RUN_ATTEMPT", "2")):
            with patch.dict(self.env, {key: value}):
                self.assertRaises(ValueError, self.select)
        self.m["head"]["repo"]["id"] = 7
        self.assertRaises(ValueError, self.select)
        self.r["base"]["sha"] = "a"*40
        self.assertRaises(ValueError, stack.link, self.f, self.r)

    def test_ambiguous_pull_or_foreign_origin(self):
        for records in ([], [self.f]*2, [dict(self.f, draft=False)], [dict(self.f, state="closed")]):
            with patch.object(subprocess, "check_output", return_value=json.dumps(records)):
                self.assertRaises(ValueError, stack.pull, stack.FEATURE)

    def test_unique_exact_receipt(self):
        with patch.object(stack, "producer", return_value={"id": 5}), patch.object(stack, "api"):
            for log in ("time wrong", "time correct\ntime correct", "time correct"):
                with patch.object(subprocess, "check_output", return_value=log):
                    args = self.r, 4, "rehearse-lambda.yml", "correct"
                    if log == "time correct":
                        stack.receipt(*args)
                    else:
                        self.assertRaises(ValueError, stack.receipt, *args)

    def test_real_multi_commit_history_even_after_revert(self):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                                "user.email=test@example.invalid", *args], cwd=tmp, text=True).strip()

            def commit(file, text):
                path = Path(tmp) / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                git("add", file)
                git("commit", "-qm", "fixture")
                return git("rev-parse", "HEAD")

            git("init", "-q")
            base = commit("app.go", "a")
            self.f["head"]["sha"] = self.r["base"]["sha"] = base
            with patch.object(stack, "git", side_effect=git):
                self.r["head"]["sha"] = commit("docs/rehearsal/release.md", "first")
                self.assertRaises(ValueError, stack.link, self.f, self.r)
                self.r["head"]["sha"] = commit("docs/rehearsal/release.md", "second")
                stack.link(self.f, self.r)
                commit("app.go", "changed")
                self.r["head"]["sha"] = commit("app.go", "a")
                self.assertRaises(ValueError, stack.link, self.f, self.r)
                self.assertRaises(ValueError, stack.link, self.f, self.r, advanced=True)
                self.r["head"]["sha"] = git("rev-parse", "HEAD~2")
                git("switch", "-qc", "advanced", base)
                self.f["head"]["sha"] = self.r["base"]["sha"] = commit("app.go", "new Feature")
                self.assertRaises(ValueError, stack.link, self.f, self.r)
                self.assertEqual(stack.link(self.f, self.r, advanced=True), base)
                self.r["base"]["sha"] = base
                self.assertEqual(stack.link(self.f, self.r, advanced=True), base)
                self.r["base"]["sha"] = self.r["head"]["sha"]
                self.assertRaises(ValueError, stack.link, self.f, self.r, advanced=True)

    def test_no_build_upload_or_write(self):
        raw = Path(".github/workflows/rehearse-lambda.yml").read_text()
        workflow = yaml.load(raw, Loader=yaml.BaseLoader)
        self.assertEqual(workflow["permissions"], dict.fromkeys(["contents", "actions", "pull-requests"], "read"))
        self.assertEqual(workflow["on"], {"pull_request": {"branches": list(stack.STAGES)}})
        for value in ("upload-artifact", "package_go", "go build", "workflow_dispatch"):
            self.assertNotIn(value, raw)
        self.assertIn("artifact-ids: ${{ steps.source.outputs.artifact }}", raw)
