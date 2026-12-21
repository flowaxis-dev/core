from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import yaml

from offline.hosted_zip import (BUILD, PREVIEW, PROJECT, REPO, artifact, dependency_locks, evidence, job_log,
                                producer, select, verify_upload)


class HostedZipTests(unittest.TestCase):
    def setUp(self):
        self.pr = dict(number=1, head=dict(repo=dict(id=REPO), ref="feature/api", sha="a"*40),
                       base=dict(repo=dict(id=REPO), ref="release/0.1.0", sha="b"*40))
        self.run = dict(id=71, run_attempt=1, repository=dict(id=REPO), head_repository=dict(id=REPO),
                        head_sha="a"*40, status="completed", conclusion="success", event="pull_request",
                        path=".github/workflows/check.yml", pull_requests=[deepcopy(self.pr)])
        self.page = dict(total_count=1, workflow_runs=[self.run])
        self.item = dict(id=31, name="lambda-71-1.zip", size_in_bytes=100, expired=False,
                         expires_at="1970-01-01T00:03:20Z",
                         workflow_run=dict(id=71, repository_id=REPO, head_repository_id=REPO, head_sha="a"*40))

    def test_wait_for_the_exact_pr_run(self):
        self.assertIsNone(producer(dict(total_count=0, workflow_runs=[]), self.pr, 72))
        self.assertEqual(producer(self.page, self.pr, 72), self.run)
        self.run["status"] = "queued"
        self.assertIsNone(producer(self.page, self.pr, 72))
        self.run["status"] = "completed"
        for fields in (dict(run_attempt=2), dict(id=72), dict(head_sha="z"*40), dict(conclusion="failure"),
                       dict(head_repository={"id": 7}), dict(event="push")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                producer(dict(total_count=1, workflow_runs=[dict(self.run, **fields)]), self.pr, 72)
        self.pr["base"]["sha"] = "d"*40
        self.assertRaises(ValueError, producer, self.page, self.pr, 72)

    def test_merged_pr_binds_branch_and_a_run_before_the_merge(self):
        merged = dict(deepcopy(self.pr), merged_at="2026-12-21T08:30:44Z")
        run = dict(self.run, pull_requests=[], head_branch="feature/api", created_at="2026-12-21T07:49:09Z")
        self.assertEqual(producer(dict(total_count=1, workflow_runs=[run]), merged, 72), run)
        for fields in (dict(head_branch="feature/other"), dict(created_at="2026-12-21T08:30:44Z"),
                       dict(created_at="2026-12-21T09:00:00Z"), dict(created_at="bad"),
                       dict(conclusion="failure"), dict(head_sha="z"*40), dict(run_attempt=2)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                producer(dict(total_count=1, workflow_runs=[dict(run, **fields)]), merged, 72)
        # An open PR never accepts a run without the API association.
        self.assertRaises(ValueError, producer, dict(total_count=1, workflow_runs=[run]), self.pr, 72)

    def test_ambiguous_or_incomplete_inventory(self):
        for count in (1, 2):
            self.assertRaises(ValueError, producer, dict(total_count=count, workflow_runs=[self.run]*2), self.pr, 72)

    def test_reject_wrong_artifact(self):
        self.assertEqual(artifact(dict(total_count=1, artifacts=[self.item]), self.run, 100), self.item)
        for fields in (dict(name="lambda-71-2.zip"), dict(expired=True), dict(id=-1),
                       dict(expires_at="1970-01-01T00:03:20"),
                       dict(size_in_bytes=0), dict(size_in_bytes=51*1024**2),
                       dict(workflow_run=dict(self.item["workflow_run"], id=9))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                artifact(dict(total_count=1, artifacts=[dict(self.item, **fields)]), self.run, 100)
        self.assertRaises(ValueError, artifact, dict(total_count=1, artifacts=[self.item]), self.run, 200)
        for items in ([], [self.item]*2):
            self.assertRaises(ValueError, artifact, dict(total_count=len(items), artifacts=items), self.run, 100)

    def test_upload_receipt_binds_original_id_even_for_identical_bytes(self):
        digest = "b"*64
        prefix = BUILD + "\tUpload\t2026-12-21T00:22:51Z "
        log = (prefix + "SHA256 digest of uploaded artifact is " + digest + "\n"
               + prefix + "Artifact lambda-71-1.zip successfully finalized. Artifact ID 31")
        verify_upload(log, self.item, digest)
        self.assertRaises(ValueError, verify_upload, log, dict(self.item, id=32), digest)
        self.assertRaises(ValueError, verify_upload, log, self.item, "a"*64)
        for bad in ("", log + "\n" + log, log.replace(BUILD, "other"), log.replace("71-1", "72-1"),
                    *log.splitlines()):
            self.assertRaises(ValueError, verify_upload, bad, self.item, digest)

    def test_reuse_blocks_missing_receipt_even_with_matching_api_digest(self):
        digest = "d"*64
        inventory = dict(total_count=1, artifacts=[dict(self.item, digest="sha256:" + digest)])
        preview = PREVIEW + "\tpreview\tFLOWAXIS_EVIDENCE " + json.dumps(dict(sha256=digest))
        with (patch("offline.hosted_zip.api", side_effect=[{}, inventory]),
              patch("offline.hosted_zip.job_log", side_effect=[preview, ""]),
              patch("offline.hosted_zip.time.time", return_value=100),
              patch("offline.hosted_zip.Candidate.verify") as verify):
            self.assertRaisesRegex(ValueError, "upload receipt", evidence, self.run, self.pr, "c"*40)
            verify.assert_called_once()

    def test_producer_job_must_match_before_reading_logs(self):
        job = dict(name=BUILD, id=99, run_id=71, run_attempt=1, head_sha="a"*40,
                   status="completed", conclusion="success")
        with patch("offline.hosted_zip.subprocess.check_output") as read:
            for fields in (dict(run_id=72), dict(run_attempt=2), dict(head_sha="b"*40),
                           dict(conclusion="failure"), dict(name="other")):
                self.assertRaises(ValueError, job_log, dict(total_count=1, jobs=[dict(job, **fields)]),
                                  self.run, BUILD)
            for jobs in ([], [job], [job, job]):
                self.assertRaises(ValueError, job_log, dict(total_count=2, jobs=jobs), self.run, BUILD)
            read.assert_not_called()

    def test_go_locks_required_and_unchanged(self):
        original = {"app/go.mod": "a"*64, "app/go.sum": "b"*64}
        self.assertEqual(len(dependency_locks(original, original.__getitem__)), 64)
        for name in original:
            changed = dict(original)
            changed[name] = "c"*64
            self.assertRaises(ValueError, dependency_locks, changed, original.__getitem__)
            del changed[name]
            self.assertRaises(ValueError, dependency_locks, changed, original.__getitem__)

    def test_no_network_on_fork_or_retry(self):
        env = dict(GITHUB_EVENT_NAME="pull_request", GITHUB_REPOSITORY=PROJECT, GITHUB_RUN_ATTEMPT="2")
        with patch("offline.hosted_zip.api") as api:
            self.assertRaises(ValueError, select, env, self.pr)
            self.pr["head"]["repo"]["id"] = 7
            self.assertRaises(ValueError, select, dict(env, GITHUB_RUN_ATTEMPT="1"), self.pr)
            api.assert_not_called()

    def test_timeout_without_fallback(self):
        env = dict(GITHUB_EVENT_NAME="pull_request", GITHUB_REPOSITORY=PROJECT, GITHUB_RUN_ATTEMPT="1",
                   GITHUB_RUN_ID="72")
        with patch("offline.hosted_zip.api", return_value=dict(total_count=0, workflow_runs=[])), \
             patch("offline.hosted_zip.time.sleep"), self.assertRaisesRegex(ValueError, "timeout"):
            select(env, self.pr)

    def test_read_only_workflow(self):
        path = Path(".github/workflows/receive-lambda.yml")
        data = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(data["on"], {"pull_request": {"branches": ["release/**"]}})
        self.assertEqual(data["permissions"], {"contents": "read", "actions": "read"})
        job = data["jobs"]["receive-lambda"]
        self.assertNotIn("permissions", job)
        self.assertEqual(job["steps"][0]["with"]["persist-credentials"], "false")
        download, previous = [s for s in job["steps"] if s.get("uses", "").startswith("actions/download-artifact@")]
        self.assertRegex(download["uses"], r"@[a-f0-9]{40}$")
        self.assertEqual(download["with"]["artifact-ids"], "${{ steps.source.outputs.artifact }}")
        self.assertEqual(download["with"]["run-id"], "${{ steps.source.outputs.producer }}")
        self.assertEqual(download["with"]["skip-decompress"], "true")
        self.assertEqual(download["with"]["digest-mismatch"], "error")
        self.assertEqual(previous["with"]["run-id"], "${{ steps.prior.outputs.producer }}")
        self.assertEqual(previous["with"]["artifact-ids"], "${{ steps.prior.outputs.artifact }}")
        self.assertEqual(previous["with"]["path"], "${{ runner.temp }}/original")
        self.assertEqual(previous["uses"], download["uses"])
        self.assertEqual(previous["if"], "steps.prior.outcome == 'success'")
        self.assertEqual(previous["with"]["skip-decompress"], "true")
        self.assertEqual(previous["with"]["digest-mismatch"], "error")
        self.assertNotIn("upload-artifact", path.read_text())
        self.assertNotIn("package_go", path.read_text())
