from contextlib import chdir
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from offline import base_resume as flow
from offline import resume_zip as stack
from offline.stacked_zip import FEATURE, STAGES


class ProtectedTests(unittest.TestCase):
    def setUp(self):
        self.before, self.after = "1"*40, "2"*40
        self.event = dict(ref="refs/heads/main", before=self.before, after=self.after,
                          repository={"id": flow.REPO}, forced=False, deleted=False, created=False)
        self.env = dict(GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY=flow.PROJECT, GITHUB_RUN_ATTEMPT="1",
                        GITHUB_REF_PROTECTED="true", GITHUB_RUN_ID="60", GITHUB_REF=self.event["ref"],
                        GITHUB_SHA=self.after)

    def test_invalid_events_before_network(self):
        with patch.object(flow, "pull") as pull:
            for change in (dict(forced=True), dict(deleted=True), dict(created=True), dict(before="0"*40),
                           dict(after=self.before), dict(repository={"id": 7}), dict(before="HEAD")):
                self.assertRaises(ValueError, flow.select, dict(self.event, **change), self.env)
            for change in (dict(GITHUB_EVENT_NAME="pull_request"), dict(GITHUB_RUN_ATTEMPT="2"),
                           dict(GITHUB_REF_PROTECTED="false"), dict(GITHUB_SHA=self.before)):
                self.assertRaises(ValueError, flow.select, self.event, dict(self.env, **change))
            for name in ("refs/tags/main", "refs/heads/feature/a", "refs/heads/release/bad"):
                self.assertRaises(ValueError, flow.select, dict(self.event, ref=name), dict(self.env, GITHUB_REF=name))
            pull.assert_not_called()

    def test_moved_checkout_non_forward_or_intermediate_input_change(self):
        for replies in ([self.before], [self.after, self.after], [self.after, self.before, "changed"]):
            with patch.object(flow, "git", side_effect=replies):
                self.assertRaises(ValueError, flow.advance, self.event, self.env)

    def test_stale_receipt_blocks_release_and_main(self):
        with patch.object(flow, "select", return_value=({}, {"receipt": "fresh"})), patch.object(flow, "simulate") as run:
            for stage in ("release", "main"):
                self.assertRaises(ValueError, flow.run, self.event, dict(self.env, STAGE=stage, RECEIPT="stale"))
            run.assert_not_called()

    def test_trigger_is_read_only(self):
        raw = Path(".github/workflows/protected-lambda.yml").read_text()
        workflow = yaml.load(raw, Loader=yaml.BaseLoader)
        self.assertEqual(workflow["on"], {"push": {"branches": ["main", "release/**"]}})
        self.assertEqual(workflow["permissions"], dict.fromkeys(["contents", "actions", "pull-requests"], "read"))
        self.assertEqual(workflow["concurrency"], {"group": "protected-lambda", "cancel-in-progress": "false"})
        job = workflow["jobs"]["resume-protected"]
        self.assertIn("github.ref_protected", job["if"])
        self.assertNotIn("permissions", job)
        checkout, setup, select, download, release, main = job["steps"]
        self.assertEqual(checkout["with"], {"persist-credentials": "false", "fetch-depth": "0"})
        for step in (download, release, main):
            self.assertEqual(step["if"], "steps.selection.outputs.promote == 'true'")
        self.assertEqual(download["with"]["artifact-ids"], "${{ steps.selection.outputs.artifact }}")
        self.assertEqual(download["with"]["run-id"], "${{ steps.selection.outputs.producer }}")
        self.assertEqual(download["with"]["skip-decompress"], "true")
        self.assertEqual(download["with"]["digest-mismatch"], "error")
        self.assertEqual(release["env"]["RECEIPT"], "${{ steps.selection.outputs.receipt }}")
        self.assertEqual(main["env"]["RECEIPT"], "${{ steps.release.outputs.receipt }}")
        for step in (select, release, main):
            self.assertEqual(step["run"], "python -B -m offline.base_resume")
        for blocked in ("upload-artifact", "go build", "package_go", "workflow_dispatch", "id-token"):
            self.assertNotIn(blocked, raw)

    def history(self, branch, sha):
        run = dict(id=60, path=".github/workflows/protected-lambda.yml", head_branch=branch,
                   event="push", head_sha=sha, repository={"id": flow.REPO}, head_repository={"id": flow.REPO},
                   status="completed", conclusion="success", run_attempt=1)
        return dict(total_count=1, workflow_runs=[run])

    def test_only_verified_completions_suppress_promotion(self):
        page = self.history("main", self.after)
        run = page["workflow_runs"][0]
        key = "a"*64
        marker = "resume-protected\tResume Main\t2026-12-20T00:00:00Z Protected completion 60 " + key
        with patch.object(flow, "api", return_value=page), patch.object(flow, "check_output") as log:
            for invalid in ("", marker.replace("60 ", "61 "), marker.replace("Main", "Release"), marker+"\n"+marker):
                log.return_value = invalid
                self.assertRaises(ValueError, flow.completed, "main", self.after, key)
            log.return_value = marker
            self.assertFalse(flow.completed("main", self.after, "b"*64))
            self.assertTrue(flow.completed("main", self.after, key))
            log.return_value = marker.replace("Resume Main", "Verify both protected tips and original Feature receipt").replace(
                "Protected completion", "Duplicate protected promotion")
            self.assertFalse(flow.completed("main", self.after, "b"*64))
            log.reset_mock()
            for field, bad in (("head_sha", self.before), ("repository", {"id": 7}), ("run_attempt", 2),
                               ("event", "pull_request"), ("status", "in_progress")):
                with patch.dict(run, {field: bad}):
                    self.assertRaises(ValueError, flow.completed, "main", self.after, key)
            for field, bad in (("path", "other"), ("head_branch", "unrelated"), ("conclusion", "failure"),
                               ("status", "queued")):
                with patch.dict(run, {field: bad}):
                    self.assertFalse(flow.completed("main", self.after, key))
            page["total_count"] = 2
            self.assertRaises(ValueError, flow.completed, "main", self.after, key)
            log.assert_not_called()

    def test_isolated_release_and_main_with_fixed_feature(self):
        self.rehearse(False)

    def test_simultaneous_advances_in_either_order(self):
        self.rehearse(True)

    def rehearse(self, simultaneous):
        # Only this disposable repository advances. The optional ZIP comes from the real PR receiver.
        fixture = flow.ROOT.resolve()
        incoming = os.environ.get("REHEARSAL_ZIP_DIR")
        if incoming:
            self.assertTrue(all(os.environ.get(k) for k in ("PRODUCER", "ARTIFACT", "DIGEST")))
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                                "user.email=test@example.invalid", *args], text=True).strip()

            git("init", "-q", "-b", "fixture")
            shutil.copytree(fixture, flow.ROOT)
            git("add", "-f", str(flow.ROOT))
            git("commit", "-qm", "base")
            anchor = git("rev-parse", "HEAD")
            tree = git("rev-parse", "HEAD^{tree}")

            def child(parent, label):
                return git("commit-tree", tree, "-p", parent, "-m", label)

            origin = child(anchor, "qualified")
            head = child(origin, "feature")
            release = child(child(head, "release notes"), "release review")
            main = child(child(release, "main notes"), "main review")
            Path("README.md").write_text("isolated documentation change")
            git("add", "README.md")
            git("commit", "-qm", "advance")
            after = git("rev-parse", "HEAD")
            peer = child(child(anchor, "independent notes"), "second advance") if simultaneous else anchor
            target = "release/0.1.0"
            branches = [target, FEATURE, STAGES[FEATURE], STAGES[STAGES[FEATURE]]]
            refs = dict(zip(branches, (anchor, head, release, main)))

            def ref(name):
                return dict(ref=name, sha=refs[name])

            drafts = {name: dict(number=i, base=ref(branches[i-1]), head=ref(name))
                      for i, name in enumerate(branches[1:], 1)}
            if not incoming:
                incoming = str(Path(tmp) / "incoming")
                Path(incoming).mkdir()
                Path(incoming, "sample.zip").touch()
                stub = patch.object(flow, "simulate")
                stub.start()
                self.addCleanup(stub.stop)
            values = dict(producer=int(os.getenv("PRODUCER", "5")), artifact=int(os.getenv("ARTIFACT", "9")),
                          executor="e"*40, digest=os.getenv("DIGEST", "a"*64))
            with (patch.object(stack, "pull", side_effect=drafts.get), patch.object(flow, "pull", side_effect=drafts.get),
                  patch.object(flow, "previous_origin", return_value=origin),
                  patch.object(flow, "qualified", return_value=values) as checked,
                  patch.object(stack, "live_tip", side_effect=refs.get), patch.object(flow, "live_tip", side_effect=refs.get)):
                with patch.object(flow, "live_tip", side_effect=[anchor, after, anchor, anchor]):
                    refs.update({target: anchor, "main": after})
                    self.assertRaisesRegex(ValueError, "tips moved", flow.select,
                                           dict(self.event, before=anchor, after=after), dict(self.env, GITHUB_SHA=after))
                receipts = set()
                for branch in (target, "main"):
                    refs.update({target: peer, "main": peer, branch: after})
                    event = dict(self.event, ref="refs/heads/"+branch, before=anchor, after=after)
                    env = dict(self.env, GITHUB_REF=event["ref"], GITHUB_SHA=after, INCOMING=incoming,
                               GITHUB_OUTPUT="result")
                    decision = Path(f"selection-{len(receipts)}")
                    with patch.object(flow, "api", return_value=dict(total_count=0, workflow_runs=[])):
                        flow.run(event, dict(env, GITHUB_OUTPUT=decision))
                    self.assertIn("promote=true", decision.read_text().splitlines())
                    _, selection = flow.select(event, env)
                    self.assertEqual(checked.call_args.kwargs["historical_base"], anchor)
                    self.assertEqual((selection["release"], selection["main"]), (refs[target], refs["main"]))
                    receipts.add(selection["receipt"])
                    flow.run(event, dict(env, STAGE="release", RECEIPT=selection["receipt"]))
                    receipt = Path("result").read_text().splitlines()[-1].split("=")[1]
                    with patch.object(flow, "print", wraps=print, create=True) as output:
                        flow.run(event, dict(env, STAGE="main", RECEIPT=receipt))
                    output.assert_any_call("Protected completion", "60", selection["delivery"])
                    other = target if branch == "main" else "main"
                    if simultaneous:
                        git("checkout", "-q", "--detach", peer)
                        second = dict(event, ref="refs/heads/"+other, after=peer)
                        second_env = dict(env, GITHUB_SHA=peer, GITHUB_REF=second["ref"], GITHUB_RUN_ID="61",
                                          GITHUB_OUTPUT="duplicate")
                        marker = "resume-protected\tResume Main\tstamp Protected completion 60 " + selection["delivery"]
                        with (patch.object(flow, "api", return_value=self.history(branch, after)) as history,
                              patch.object(flow, "check_output", return_value=marker), patch.object(flow, "simulate") as promote):
                            flow.run(second, second_env)
                            history.assert_called_once_with(f"runs?event=push&head_sha={after}&per_page=100")
                            promote.assert_not_called()
                            self.assertFalse(Path("duplicate").exists())
                        git("checkout", "-q", "--detach", after)
                    refs[other] = child(peer, "newer peer")
                    self.assertRaisesRegex(ValueError, "snapshot changed", flow.run, event,
                                           dict(env, STAGE="main", RECEIPT=receipt))
                    # The next selection must start at Release with a new receipt.
                    _, fresh = flow.select(event, env)
                    self.assertNotEqual(receipt, fresh["receipt"])
                    self.assertNotEqual(selection["delivery"], fresh["delivery"])
                    refs[other] = anchor
                    refs[branch] = anchor
                    self.assertRaisesRegex(ValueError, "superseded", flow.select, event, env)
                self.assertEqual(len(receipts), 2)
                module = flow.ROOT / "app/go.mod"
                initial = module.read_bytes()
                for content in (initial + b"\n// drift\n", initial):
                    module.write_bytes(content)
                    git("commit", "-qam", "change inputs")
                reverted = git("rev-parse", "HEAD")
                self.assertRaisesRegex(ValueError, "changed delivery inputs", flow.advance,
                                       dict(event, before=after, after=reverted), dict(env, GITHUB_SHA=reverted))
                git("checkout", "-q", "--detach", after)
                refs.update({target: reverted, "main": after})
                self.assertRaisesRegex(ValueError, "protected history", flow.select, event, env)
                refs[target] = child(origin, "unqualified fork")
                self.assertRaises(ValueError, flow.select, event, env)
