import json
from pathlib import Path
import unittest
from unittest.mock import patch

from integration.mvp import ROOT, build, verify_feature
from tools.feature import prepare
from tools.provenance import MATRIX, fingerprint


class MVPTests(unittest.TestCase):
    def test_same_run_only(self):
        source = prepare(ROOT, "feature/example")
        env = dict(GITHUB_ACTIONS="true", GITHUB_BASE_REF="release/0.1.0", GITHUB_SHA="a"*40,
                   GITHUB_WORKFLOW_SHA="b"*40, GITHUB_RUN_ID="11", GITHUB_RUN_ATTEMPT="2",
                   GITHUB_REPOSITORY_ID="42")
        record = dict(profile="examples/aws-lambda", kind="zip", subject="zip", arch="arm64",
                      sha256="f"*64, config=source["config"], locks=fingerprint(source["locks"]),
                      matrix=fingerprint(MATRIX), revision="a"*40, core="b"*40, run=11, attempt=2,
                      repository_id=42, event="pull_request")
        verify_feature(source, "f"*64, dict(env, FEATURE_RECORD=json.dumps(record)))
        for key in record:
            changed = dict(record, **{key: "other"})
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_feature(source, "f"*64, dict(env, FEATURE_RECORD=json.dumps(changed)))
        with self.assertRaises(KeyError):
            verify_feature(source, "f"*64, env)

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
