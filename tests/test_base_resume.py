from contextlib import chdir
import json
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
        with patch.object(flow, "select", return_value=({}, {"receipt": "fresh", "owner": "main"})), patch.object(flow, "simulate") as run:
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

    def test_activity_is_scoped_and_waits_for_the_exact_tip(self):
        branch = "release/0.1.0"
        row = dict(ref="refs/heads/" + branch, after=self.after, before=self.before,
                   id=123, activity_type="pr_merge", timestamp="2026-12-20T23:59:00Z")
        with patch.object(flow, "check_output") as read, patch.object(flow.time, "sleep"):
            read.side_effect = ["[]", json.dumps([dict(row, after=self.before)]), json.dumps([row])]
            self.assertEqual(flow.activity(branch, self.after)[1:], (123, self.before))
            self.assertIn("activity?ref=refs%2Fheads%2Frelease%2F0.1.0&direction=desc&per_page=1",
                          read.call_args.args[0][-1])
            read.side_effect = None
            for bad in ([], [row, row], [dict(row, ref="refs/heads/main")], [dict(row, activity_type="force_push")],
                        [dict(row, before="0"*40)], [dict(row, timestamp="bad")], [dict(row, id=True)]):
                read.return_value = json.dumps(bad)
                self.assertRaises(ValueError, flow.activity, branch, self.after)

    def test_same_pair_has_one_owner_regardless_of_event_order(self):
        tips = {"release/0.1.0": "2"*40, "main": "3"*40}
        for release, main, expected in ((1, 2, "main"), (2, 1, "release/0.1.0")):
            with patch.object(flow, "activity", side_effect=lambda name, tip: (
                    (2026, 12, 20, 12, 0, 0), main if name == "main" else release, self.before)):
                for branch in tips:
                    selected, _ = flow.owner(tips, self.before, branch, self.before)
                    self.assertEqual(selected, expected)
                self.assertRaises(ValueError, flow.owner, tips, self.before, "main", "4"*40)
        with patch.object(flow, "activity", side_effect=[((2026, 1, 2), 1, self.before),
                                                        ((2026, 1, 1), 2, self.before)]):
            self.assertEqual(flow.owner(tips, self.before, "main", self.before)[0], "release/0.1.0")
        with patch.object(flow, "activity", return_value=((2026,), 1, self.before)):
            self.assertRaises(ValueError, flow.owner, tips, self.before, "main", self.before)

    def test_claim_survives_interruption_before_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            incoming = Path(tmp, "incoming")
            incoming.mkdir()
            (incoming / "sample.zip").touch()
            values = dict(owner="main", receipt="fresh", delivery="a"*64, digest="d"*64, executor="e"*40,
                          origin=self.before, release=self.after, main="3"*40)
            pr = {"base": {"ref": "release/0.1.0"}}
            with (patch.object(flow, "select", return_value=(pr, values)),
                  patch.object(flow, "simulate", return_value=flow.expected_effect(pr, values)) as simulate,
                  patch.object(flow, "print", create=True, side_effect=OSError("lost completion"))):
                for stage in ("release", "main"):
                    env = dict(self.env, INCOMING=incoming, RUNNER_TEMP=tmp, GITHUB_OUTPUT=Path(tmp, "out"),
                               STAGE=stage, RECEIPT="fresh")
                    self.assertRaises(OSError, flow.run, self.event, env)
                    self.assertRaises(FileExistsError, flow.run, self.event, env)
                    simulate.assert_called_once()
                    simulate.reset_mock()
                    if stage == "main":
                        with tempfile.TemporaryDirectory() as other:
                            self.assertRaises(FileExistsError, flow.run, self.event,
                                              dict(env, RUNNER_TEMP=other, MOCK_TARGET=tmp))
                            simulate.assert_not_called()

    def test_refuse_uncertain_or_divergent_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            pr = {"base": {"ref": "release/0.1.0"}}
            values = dict(owner="main", delivery="a"*64, receipt="fresh", digest="d"*64, main=self.after)
            env = dict(self.env, MOCK_TARGET=tmp, RUNNER_TEMP=tmp, GITHUB_OUTPUT=Path(tmp, "out"))
            key = flow.fingerprint([flow.REPO, self.event["ref"], self.before, self.after])
            with patch.object(flow, "select", return_value=(pr, values)), patch.object(flow, "simulate") as simulate:
                self.assertRaises(ValueError, flow.run, self.event, dict(env, CONFIRM_ONLY="1"))
                Path(tmp, key+".claim").touch()
                self.assertRaises(ValueError, flow.run, self.event, env)
                active = Path(tmp, key+".json")
                valid = dict(event=key, delivery=values["delivery"], effect=flow.expected_effect(pr, values))
                for change in (dict(event="other"), dict(delivery="other")):
                    active.write_text(json.dumps(dict(valid, **change)))
                    self.assertRaises(ValueError, flow.run, self.event, env)
                active.write_text("{")
                self.assertRaises(ValueError, flow.run, self.event, env)
                for bad in (dict(alias=2), dict(versions=2), dict(tag="v9"), dict(revision=self.before),
                            dict(digest="0"*64), dict(function="other")):
                    active.write_text(json.dumps(dict(event=key, delivery=values["delivery"],
                                                      effect=dict(flow.expected_effect(pr, values), **bad))))
                    self.assertRaises(ValueError, flow.run, self.event, env)
                simulate.assert_not_called()
                self.assertFalse(env["GITHUB_OUTPUT"].exists())

    def test_isolated_release_and_main_with_fixed_feature(self):
        self.rehearse(False)

    def test_simultaneous_advances_in_either_order(self):
        self.rehearse(True)

    def confirm(self, event, env):
        with tempfile.TemporaryDirectory() as runner, patch.object(flow, "simulate") as promote:
            retry = dict(env, RUNNER_TEMP=runner, GITHUB_OUTPUT=Path(runner, "decision"),
                         GITHUB_RUN_ID="62", CONFIRM_ONLY="1")
            retry.pop("INCOMING")
            with patch.object(flow, "print", create=True, wraps=print) as log:
                flow.run(event, retry)
            self.assertEqual(log.call_args.args[0], "Confirmed existing promotion")
            self.assertEqual(list(Path(runner).iterdir()), [])
            promote.assert_not_called()

    def test_confirm_same_event(self):
        if "RESTORED_TARGET" in os.environ:
            self.assertTrue(os.environ["RESTORED_TARGET"])
            self.rehearse(True, restore=True)
        else:
            raw = Path(".github/workflows/receive-lambda.yml").read_text()
            jobs = yaml.load(raw, Loader=yaml.BaseLoader)["jobs"]
            recovery = jobs["confirm-delivery"]
            self.assertEqual(recovery["needs"], ["receive-lambda", "resume-stack"])
            self.assertEqual(recovery["permissions"], {"contents": "read"})
            self.assertEqual(jobs["resume-stack"]["outputs"]["target"], "${{ steps.drill.outputs.target }}")
            step = recovery["steps"][-1]
            self.assertEqual(step["env"]["RESTORED_TARGET"], "${{ needs.resume-stack.outputs.target }}")
            self.assertIn("-k test_confirm_same_event", step["run"])
            for blocked in ("download-artifact", "upload-artifact", "go build", "package_go"):
                self.assertNotIn(blocked, str(recovery))

    def rehearse(self, simultaneous, restore=False):
        # Only this disposable repository advances. The optional ZIP comes from the real PR receiver.
        fixture = flow.ROOT.resolve()
        incoming = os.environ.get("REHEARSAL_ZIP_DIR")
        if incoming:
            self.assertTrue(all(os.environ.get(k) for k in ("PRODUCER", "ARTIFACT", "DIGEST")))
        # Fixed synthetic Git dates reproduce the exact push on the recovery runner.
        dates = dict.fromkeys(("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"), "2026-12-20T12:00:00Z")
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            destination = Path(tmp, "destination")
            destination.mkdir()

            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                                "user.email=test@example.invalid", *args], text=True,
                                               env=dict(os.environ, **dates)).strip()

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
            if not incoming and not restore:
                incoming = str(Path(tmp) / "incoming")
                Path(incoming).mkdir()
                Path(incoming, "sample.zip").touch()
                stub = patch.object(flow, "simulate")
                stub.start()
                self.addCleanup(stub.stop)
            values = dict(producer=int(os.getenv("PRODUCER", "5")), artifact=int(os.getenv("ARTIFACT", "9")),
                          executor="e"*40, digest=os.getenv("DIGEST", "a"*64))
            with (patch.object(flow, "merged", return_value=None),
                  patch.object(stack, "pull", side_effect=drafts.get), patch.object(flow, "pull", side_effect=drafts.get),
                  patch.object(flow, "activity", side_effect=lambda name, tip: (
                      (2026, 12, 20, 12, 0, 0), 2 if tip == after else 1, anchor)),
                  patch.object(flow, "previous_origin", return_value=origin),
                  patch.object(flow, "qualified", return_value=values) as checked,
                  patch.object(stack, "live_tip", side_effect=refs.get), patch.object(flow, "live_tip", side_effect=refs.get)):
                with patch.object(flow, "live_tip", side_effect=[anchor, after, anchor, anchor]):
                    refs.update({target: anchor, "main": after})
                    self.assertRaisesRegex(ValueError, "tips moved", flow.select,
                                           dict(self.event, before=anchor, after=after), dict(self.env, GITHUB_SHA=after))
                receipts = set()
                for branch in (("main",) if restore else (target, "main")):
                    refs.update({target: peer, "main": peer, branch: after})
                    event = dict(self.event, ref="refs/heads/"+branch, before=anchor, after=after)
                    env = dict(self.env, GITHUB_REF=event["ref"], GITHUB_SHA=after, INCOMING=incoming,
                               GITHUB_OUTPUT="result", RUNNER_TEMP=tmp, MOCK_TARGET=destination)
                    key = flow.fingerprint([flow.REPO, event["ref"], anchor, after])
                    active = destination / (key + ".json")
                    if restore:
                        active.write_text(os.environ["RESTORED_TARGET"], encoding="utf-8")
                        self.confirm(event, env)
                        return
                    if not os.environ.get("REHEARSAL_ZIP_DIR"):
                        stubbed = dict(values, main=refs["main"])
                        flow.simulate.return_value = flow.expected_effect(drafts[FEATURE], stubbed)
                    decision = Path(f"selection-{len(receipts)}")
                    flow.run(event, dict(env, GITHUB_OUTPUT=decision))
                    self.assertIn("promote=true", decision.read_text().splitlines())
                    _, selection = flow.select(event, env)
                    self.assertEqual(checked.call_args.kwargs["historical_base"], anchor)
                    self.assertEqual((selection["release"], selection["main"]), (refs[target], refs["main"]))
                    receipts.add(selection["receipt"])
                    flow.run(event, dict(env, STAGE="release", RECEIPT=selection["receipt"]))
                    receipt = Path("result").read_text().splitlines()[-1].split("=")[1]
                    main_env = dict(env, STAGE="main", RECEIPT=receipt)
                    if simultaneous and branch == "main":
                        # Crash at the first log write after simulated PROD readback.
                        with patch.object(flow, "print", create=True, side_effect=OSError("lost marker")):
                            self.assertRaisesRegex(OSError, "lost marker", flow.run, event, main_env)
                        print("Interrupted before completion", selection["delivery"], selection["artifact"])
                        self.confirm(event, env)
                        if os.environ.get("REHEARSAL_ZIP_DIR") and os.environ.get("GITHUB_OUTPUT"):
                            # Only the observed public fixture state crosses the job boundary.
                            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                                print("target=" + active.read_text(encoding="utf-8"), file=out)
                    else:
                        flow.run(event, main_env)
                    other = target if branch == "main" else "main"
                    if simultaneous:
                        git("checkout", "-q", "--detach", peer)
                        second = dict(event, ref="refs/heads/"+other, after=peer)
                        runner = Path(tmp, "peer-" + str(len(receipts)))
                        runner.mkdir()
                        second_env = dict(env, RUNNER_TEMP=runner, GITHUB_SHA=peer, GITHUB_REF=second["ref"], GITHUB_RUN_ID="61",
                                          GITHUB_OUTPUT=runner / "output")
                        # No peer Actions run or completion marker is available to this runner.
                        with patch.object(flow, "simulate") as promote:
                            flow.run(second, second_env)
                            self.assertRaisesRegex(ValueError, "only the selected push", flow.run, second,
                                                   dict(second_env, STAGE="main", RECEIPT=receipt))
                            promote.assert_not_called()
                            self.assertEqual(list(runner.iterdir()), [])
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


class IntegratedTests(unittest.TestCase):
    """Protected pushes after the foundation PR merged into release/X.Y.Z."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        fixture = flow.ROOT.resolve()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.cwd)
        dates = dict.fromkeys(("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"), "2026-12-21T12:00:00Z")

        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                            "user.email=test@example.invalid", *args], text=True,
                                           env=dict(os.environ, **dates)).strip()
        self.git = git
        git("init", "-q", "-b", "fixture")
        shutil.copytree(fixture, flow.ROOT)
        git("add", "-f", str(flow.ROOT))
        git("commit", "-qm", "base")
        self.fork = git("rev-parse", "HEAD")
        tree = git("rev-parse", "HEAD^{tree}")
        self.tree = tree
        self.origin = self.child(self.fork, "qualified")
        self.head = self.child(self.origin, "feature notes")
        self.merge = git("commit-tree", tree, "-p", self.fork, "-p", self.head, "-m", "Merge foundation")
        docs = self.child(self.merge, "release docs")
        self.main = git("commit-tree", tree, "-p", self.fork, "-p", docs, "-m", "Promote to main")
        git("checkout", "-q", "--detach", docs)
        Path("README.md").write_text("post-merge documentation")
        git("add", "README.md")
        git("commit", "-qm", "docs")
        self.release = git("rev-parse", "HEAD")
        self.target = "release/0.1.0"
        self.refs = {self.target: self.release, "main": self.main}
        self.pr = dict(number=1, state="closed", draft=False, merged_at="2026-12-21T08:30:44Z",
                       merge_commit_sha=self.merge,
                       head=dict(ref=FEATURE, sha=self.head, repo={"id": flow.REPO}),
                       base=dict(ref=self.target, sha=self.fork, repo={"id": flow.REPO}))
        self.values = dict(producer=5, artifact=9, executor="e"*40, digest="a"*64)
        self.event = dict(ref="refs/heads/" + self.target, before=docs, after=self.release,
                          repository={"id": flow.REPO}, forced=False, deleted=False, created=False)
        self.env = dict(GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY=flow.PROJECT, GITHUB_RUN_ATTEMPT="1",
                        GITHUB_REF_PROTECTED="true", GITHUB_RUN_ID="60", GITHUB_REF=self.event["ref"],
                        GITHUB_SHA=self.release)
        stubs = (patch.object(flow, "merged", side_effect=lambda branch: self.pr),
                 patch.object(flow, "pull", side_effect=AssertionError("draft lookup")),
                 patch.object(flow, "live_tip", side_effect=lambda name: self.refs[name]),
                 patch.object(flow, "previous_origin", side_effect=lambda pr, head, receiver: self.origin),
                 patch.object(flow, "qualified", side_effect=lambda *a, **k: dict(self.values)),
                 patch.object(flow, "activity", side_effect=lambda name, tip: (
                     (2026, 12, 21, 12, 0, 0), 2 if tip == self.event["after"] else 1, self.event["before"])))
        self.mocks = [stub.start() for stub in stubs]
        for stub in stubs:
            self.addCleanup(stub.stop)

    def child(self, parent, label):
        return self.git("commit-tree", self.tree, "-p", parent, "-m", label)

    def test_release_push_after_merge_selects_original_origin(self):
        pr, values = flow.select(self.event, self.env)
        self.assertIs(pr, self.pr)
        self.assertEqual((values["origin"], values["release"], values["main"], values["owner"]),
                         (self.origin, self.release, self.main, self.target))
        self.assertEqual(self.mocks[4].call_args.kwargs["historical_base"], self.fork)
        self.mocks[1].assert_not_called()

    def test_main_push_after_merge(self):
        self.git("checkout", "-q", "--detach", self.main)
        event = dict(self.event, ref="refs/heads/main", before=self.merge, after=self.main)
        with patch.object(flow, "activity", side_effect=lambda name, tip: (
                (2026, 12, 21, 12, 0, 0), 2 if name == "main" else 1, self.merge)):
            _, values = flow.select(event, dict(self.env, GITHUB_REF=event["ref"], GITHUB_SHA=self.main))
        self.assertEqual(values["owner"], "main")

    def test_wrong_merge_parents_or_off_the_release_line(self):
        for fork in (self.origin, self.head):
            self.pr["base"]["sha"] = fork
            self.assertRaisesRegex(ValueError, "foundation merge", flow.select, self.event, self.env)
        self.pr["base"]["sha"] = self.fork
        side = self.git("commit-tree", self.tree, "-p", self.child(self.fork, "other"), "-p", self.merge, "-m", "x")
        self.git("checkout", "-q", "--detach", side)
        self.refs[self.target] = side
        event = dict(self.event, before=self.merge, after=side)
        self.assertRaisesRegex(ValueError, "foundation merge", flow.select, event, dict(self.env, GITHUB_SHA=side))

    def test_input_change_after_merge_even_if_reverted(self):
        module = flow.ROOT / "app/go.mod"
        initial = module.read_bytes()
        for content in (initial + b"\n// drift\n", initial):
            module.write_bytes(content)
            self.git("commit", "-qam", "change inputs")
        reverted = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "--detach", self.release)
        self.refs["main"] = reverted
        self.assertRaisesRegex(ValueError, "protected history", flow.select, self.event, self.env)

    def test_unqualified_origin_or_superseded_push(self):
        self.origin = self.child(self.fork, "unrelated")
        self.assertRaisesRegex(ValueError, "delivery inputs", flow.select, self.event, self.env)
        self.refs[self.target] = self.merge
        self.assertRaisesRegex(ValueError, "superseded", flow.select, self.event, self.env)

    def test_merged_lookup_requires_exactly_one_merged_foundation(self):
        row = dict(self.pr)
        with patch.object(flow, "check_output") as read:
            for rows, expected in (([dict(row, state="open", merged_at=None)], None), ([row], row)):
                read.return_value = json.dumps(rows)
                self.assertEqual(MERGED(FEATURE), expected)
            for rows in ([], [dict(row, merged_at=None)], [row, row], [dict(row, draft=True)],
                         [dict(row, merge_commit_sha=None)], [dict(row, base=dict(row["base"], ref="main"))],
                         [dict(row, head=dict(row["head"], repo={"id": 7}))], [dict(row, merged_at="later")]):
                read.return_value = json.dumps(rows)
                with self.subTest(rows=rows):
                    self.assertRaises(ValueError, MERGED, FEATURE)


# The original lookup, captured before the selection tests stub it.
MERGED = flow.merged
