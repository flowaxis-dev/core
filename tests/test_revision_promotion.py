import json
import unittest
from unittest.mock import patch

from offline import revision_promotion as promotion
from offline.hosted_zip import PROJECT, REPO


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.feature, self.release, self.main, self.base = [c*40 for c in "abcd"]
        self.refs = (self.feature, self.release, self.main, self.base)
        self.replies = [self.main, self.base + " " + self.release, self.feature, "e"*40, "e"*40, ""]
        self.pr = dict(number=1, head=dict(repo=dict(id=REPO), ref="feature/api", sha=self.release),
                       base=dict(repo=dict(id=REPO), ref="release/0.1.0", sha=self.base))
        self.run = dict(id=11, run_attempt=1, event="pull_request", status="completed", conclusion="success",
                        repository=dict(id=REPO), head_repository=dict(id=REPO), head_sha=self.feature,
                        path=".github/workflows/check.yml", pull_requests=[self.pr],
                        referenced_workflows=[dict(path=PROJECT + "/.github/workflows/feature.yml", sha="f"*40)])
        self.env = dict(GITHUB_SHA=self.main, GITHUB_RUN_ID="13", CURRENT_RUN="12",
                        CURRENT_DIGEST="f"*64, CURRENT_ARTIFACT="22")
        self.event = dict(before=self.feature, pull_request=self.pr)

    def test_lineage_and_inputs(self):
        with patch.object(promotion, "git", side_effect=self.replies) as git:
            promotion.lineage(*self.refs)
        for name in ("examples/aws-lambda", "contracts", "tools", "integration", ".github/workflows/feature.yml"):
            self.assertIn(name, git.call_args.args)
        for index, wrong in ((0, self.feature), (1, self.release + " " + self.base),
                             (2, self.base), (4, self.main), (5, "examples/aws-lambda/infra/main.tf"),
                             (5, "examples/aws-lambda/app/main.go")):
            replies = self.replies.copy()
            replies[index] = wrong
            with self.subTest(index=index), patch.object(promotion, "git", side_effect=replies):
                self.assertRaises(ValueError, promotion.lineage, *self.refs)

    def test_cycles_keep_one_input_revision(self):
        for before in (self.feature, "1"*40, "2"*40):
            replies = self.replies.copy()
            replies[2] = before
            replies.append(self.feature)
            if before != self.feature:
                replies.extend(self.replies + [self.feature])
            with patch.object(promotion, "git", side_effect=replies) as git:
                self.assertEqual(promotion.origin(dict(self.event, before=before), self.env), self.feature)
                self.assertIn(unittest.mock.call("log", "-1", "--first-parent", "--format=%H",
                                                 self.release, "--", *promotion.INPUTS), git.call_args_list)

    def test_no_origin_or_unrelated_origin_blocks_selection(self):
        for revision in ("", self.release, "9"*40):
            replies = self.replies + [revision]
            if revision == "9"*40:
                replies += [self.main, self.base + " " + self.release, revision, "e"*40, "e"*40, "", self.base]
            with patch.object(promotion, "git", side_effect=replies), patch.object(promotion, "api") as api:
                self.assertRaises(ValueError, promotion.previous, self.event, self.env)
                api.assert_not_called()

    def test_distinct_revisions_before_network(self):
        for before in (self.release, self.main, self.base, "HEAD", "0", ""):
            with patch.object(promotion, "api") as api:
                self.assertRaises(ValueError, promotion.previous, dict(self.event, before=before), self.env)
                api.assert_not_called()

    def previous(self, *, parents=None, artifact=21, digest="f"*64):
        candidate = dict(parents=[dict(sha=s) for s in (parents or (self.base, self.feature))],
                         tree=dict(sha="e"*40))
        result = dict(producer=11, artifact=artifact, digest=digest)
        with (patch.object(promotion, "origin", return_value=self.feature), patch.object(promotion, "git", return_value="e"*40),
              patch.object(promotion, "api", return_value=dict(total_count=1, workflow_runs=[self.run])),
              patch.object(promotion.subprocess, "check_output", return_value=json.dumps(candidate)),
              patch.object(promotion, "evidence", return_value=result)):
            return promotion.previous(self.event, self.env)

    def test_origin_run_is_the_only_source(self):
        self.assertEqual(self.previous()["artifact"], 21)
        self.assertRaises(ValueError, self.previous, artifact=22)
        self.assertRaises(ValueError, self.previous, digest="c"*64)
        self.assertRaises(ValueError, self.previous, parents=(self.base, self.release))
        self.run["head_sha"] = self.release
        self.assertRaises(ValueError, self.previous)

    def test_missing_origin_never_selects_an_intermediate_build(self):
        before = "8"*40
        event = dict(self.event, before=before)
        replies = self.replies.copy()
        replies[2] = before
        replies += [self.feature] + self.replies + [self.feature]
        with (patch.object(promotion, "git", side_effect=replies),
              patch.object(promotion, "api", return_value=dict(total_count=0, workflow_runs=[])) as api):
            self.assertRaisesRegex(ValueError, "missing independent Feature", promotion.previous, event, self.env)
            api.assert_called_once_with(f"runs?event=pull_request&head_sha={self.feature}&per_page=100")

    def test_reject_same_or_retried_producer(self):
        self.run["id"] = 12
        self.assertRaises(ValueError, self.previous)
        self.run.update(id=11, run_attempt=2)
        self.assertRaises(ValueError, self.previous)
