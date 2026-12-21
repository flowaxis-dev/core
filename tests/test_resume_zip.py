from pathlib import Path
import unittest
from unittest.mock import patch

import yaml
from offline import resume_zip as flow


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.head, self.before, self.base, self.origin = [c*40 for c in "abcd"]
        self.pr = dict(number=1, head=dict(ref=flow.FEATURE, sha=self.head),
                       base=dict(ref="release/0.1.0", sha=self.base))
        self.event = dict(pull_request=self.pr, before=self.before)
        self.env = dict(CURRENT_RUN="12", CURRENT_ARTIFACT="22", CURRENT_DIGEST="f"*64, GITHUB_RUN_ID="13")

    def select(self, changed, run, artifact, *, drift=""):
        replies = [self.before, "", changed, self.origin, drift]
        result = dict(producer=run, artifact=artifact, digest="f"*64)
        with (patch.object(flow, "git", side_effect=replies),
              patch.object(flow, "previous_origin", return_value=self.origin) as prior,
              patch.object(flow, "qualified", return_value=result)):
            selected = flow.choose(self.event, self.env)
            self.assertEqual(prior.called, not changed)
            return selected["origin"]

    def test_change_in_middle_qualifies_tested_tip(self):
        self.assertEqual(self.select("e"*40, 12, 22), self.head)
        self.assertRaises(ValueError, self.select, "e"*40, 11, 21)

    def test_unchanged_inputs_preserve_original_without_fallback(self):
        self.assertEqual(self.select("", 11, 21), self.origin)
        for run, artifact in [(11, 22), (12, 21), (12, 22)]:
            self.assertRaises(ValueError, self.select, "", run, artifact)
        self.assertRaises(ValueError, self.select, "", 11, 21, drift="changed")

    def test_previous_receipt_bound_to_before(self):
        line = f"time Selected Lambda origin {self.origin} {self.before}\n"
        args = self.pr, self.before, 13
        with patch.object(flow, "api"), patch.object(flow, "producer", return_value={"id": 10}):
            for log in ("", line*2, line.replace(self.before, self.head)):
                with patch.object(flow.subprocess, "check_output", return_value=log):
                    self.assertRaises(ValueError, flow.previous_origin, *args)
            with patch.object(flow.subprocess, "check_output", return_value=line) as logs:
                self.assertEqual(flow.previous_origin(*args), self.origin)
                self.assertEqual(logs.call_args.kwargs["encoding"], "utf-8")

    def test_only_exact_successful_parent_after_failed_non_input_commit(self):
        from offline.hosted_zip import REPO
        repo = dict(id=REPO)
        pr = dict(self.pr, head=dict(self.pr["head"], repo=repo), base=dict(self.pr["base"], repo=repo))
        def page(sha, result):
            return dict(total_count=2, workflow_runs=[
                dict(path=".github/workflows/" + name, head_sha=sha, repository=repo, head_repository=repo,
                     event="pull_request", run_attempt=1, id=n, pull_requests=[pr], status="completed", conclusion=result)
                for n, name in enumerate(("check.yml", "receive-lambda.yml"), 1)])
        def check(parent="success", change="", attempt=1, check_result="failure"):
            first = page(self.before, "failure")
            first["workflow_runs"][0].update(run_attempt=attempt, conclusion=check_result)
            line = f"time Selected Lambda origin {self.origin} {self.base}\n"
            with (patch.object(flow, "api", side_effect=[first, page(self.base, parent)]),
                  patch.object(flow, "git", side_effect=[self.base, change]),
                  patch.object(flow.subprocess, "check_output", return_value=line)):
                return flow.previous_origin(pr, self.before, 13, recover_failed=True)
        self.assertEqual(check(), self.origin)
        for args in (dict(parent="failure"), dict(change="tools"), dict(attempt=2), dict(check_result="success")):
            self.assertRaises(ValueError, check, **args)

    def test_stale_release_receipt_stops_before_simulation(self):
        values = dict(producer=12, artifact=22, digest="f"*64)
        env = dict(self.env, GITHUB_RUN_ATTEMPT="1", GITHUB_SHA="e"*40, ORIGIN=self.head,
                   PRODUCER="12", ARTIFACT="22", DIGEST="f"*64, RELEASE_RECEIPT="old", STAGE="main")
        with (patch.object(flow, "git", side_effect=["e"*40, self.base+" "+self.head, "tree", "tree"]),
              patch.object(flow, "qualified", return_value=values), patch.object(flow, "snapshot", return_value=[]),
              patch.object(flow, "simulate") as simulate):
            self.assertRaisesRegex(ValueError, "receipt mismatch", flow.resume, self.pr, env)
            simulate.assert_not_called()

    def test_live_head_drift_blocks_both_stages(self):
        drafts = [self.pr, dict(self.pr, number=2), dict(self.pr, number=3)]
        with (patch.object(flow, "pull", side_effect=drafts),
              patch.object(flow.subprocess, "check_output", return_value='{"object":{"sha":"1111111111111111111111111111111111111111"}}')):
            self.assertRaisesRegex(ValueError, "branch moved", flow.snapshot, self.pr)

    def test_read_only_job_has_no_build(self):
        raw = Path(".github/workflows/receive-lambda.yml").read_text()
        job = yaml.load(raw, Loader=yaml.BaseLoader)["jobs"]["resume-stack"]
        self.assertEqual(job["permissions"], dict.fromkeys(["contents", "actions", "pull-requests"], "read"))
        self.assertEqual(job["needs"], "receive-lambda")
        main, = [s for s in job["steps"] if s.get("name") == "Resume Main"]
        self.assertEqual(main["env"]["RELEASE_RECEIPT"], "${{ steps.release.outputs.receipt }}")
        drill = job["steps"][-1]
        self.assertIn("test_base_resume.py", drill["run"])
        self.assertEqual(drill["env"]["REHEARSAL_ZIP_DIR"], main["env"]["INCOMING"])
        self.assertNotIn("go build", raw)
        self.assertNotIn("upload-artifact", raw)
