import json
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from integration.mvp import ROOT, build, verify_feature
from tools.feature import prepare
from tools.provenance import MATRIX, fingerprint


class MVPTests(unittest.TestCase):
    def setUp(self):
        source = prepare(ROOT, "feature/example")
        env = dict(GITHUB_ACTIONS="true", GITHUB_BASE_REF="release/0.1.0", GITHUB_SHA="a"*40,
                   GITHUB_WORKFLOW_SHA="b"*40, GITHUB_RUN_ID="11", GITHUB_RUN_ATTEMPT="2",
                   GITHUB_REPOSITORY_ID="42", PR_HEAD="c"*40)
        record = dict(profile="examples/aws-lambda", kind="zip", subject="zip", arch="arm64",
                      sha256="f"*64, config=source["config"], locks=fingerprint(source["locks"]),
                      matrix=fingerprint(MATRIX), revision="a"*40, core="b"*40, run=11, attempt=2,
                      repository_id=42, event="pull_request", head="c"*40, caller="b"*40,
                      tree=subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip())
        self.source, self.record, self.env = source, record, env
        self.delivery = dict(env, FEATURE_RECORD=json.dumps(record))

    def test_same_run_only(self):
        source, record, env = self.source, self.record, self.env
        verify_feature(source, "f"*64, dict(env, FEATURE_RECORD=json.dumps(record)))
        for key in record:
            changed = dict(record, **{key: "other"})
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_feature(source, "f"*64, dict(env, FEATURE_RECORD=json.dumps(changed)))
        with self.assertRaises(KeyError):
            verify_feature(source, "f"*64, env)

    def test_release_receives_exact_file_and_builds_only_rollback(self):
        with (tempfile.TemporaryDirectory() as tmp, patch("integration.mvp.subprocess.run") as run,
              patch("integration.mvp.subprocess.check_output", return_value=self.record["tree"]),
              patch("integration.mvp.validate_zip", side_effect=["f"*64, "e"*64])):
            out = Path(tmp)
            inbox = out / "feature-zip"
            inbox.mkdir()
            original = inbox / "original.zip"
            original.write_bytes(b"original")
            build(Path("adapters"), out, env=self.delivery)
            self.assertEqual((out / "declared.zip").read_bytes(), original.read_bytes())
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[0][-1], ROOT / self.source["infra"])
            self.assertEqual(run.call_args.args[0][-3], out / "alternate.zip")

    def test_missing_extra_or_substituted_never_rebuilds(self):
        with (tempfile.TemporaryDirectory() as tmp, patch("integration.mvp.subprocess.run") as run,
              patch("integration.mvp.subprocess.check_output", return_value=self.record["tree"]),
              patch("integration.mvp.validate_zip", return_value="e"*64)):
            out = Path(tmp)
            inbox = out / "feature-zip"
            inbox.mkdir()
            for count in range(3):
                if count:
                    (inbox / str(count)).write_bytes(b"other")
                with self.subTest(count=count), self.assertRaises(ValueError):
                    build(Path("adapters"), out, env=self.delivery)
                self.assertFalse((out / "declared.zip").exists())
            run.assert_not_called()

    def test_declared_options_and_failed_iac_stop_delivery(self):
        source = prepare(ROOT, "feature/example")
        with (patch("integration.mvp.subprocess.run", side_effect=[None, None, RuntimeError("IaC")]) as run,
              patch("integration.mvp.validate_zip", return_value="f"*64),
              self.assertRaisesRegex(RuntimeError, "IaC")):
            build(Path("adapters"), Path("out"))
        for call, phase in zip(run.call_args_list, ("test", "build")):
            self.assertEqual(json.loads(call.kwargs["env"]["PHASE_JSON"]), source[phase])
            self.assertEqual(call.args[0][-1], phase)
        self.assertEqual(run.call_args.args[0][-1], ROOT / source["infra"])
        self.assertTrue(run.call_args.kwargs["check"])
