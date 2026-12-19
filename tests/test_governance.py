from pathlib import Path
import unittest
import yaml

from tools.feature import prepare
from tools.provenance import MATRIX, manifest, verify_run
from tools.versioning import check_alias

ROOT = Path(__file__).resolve().parents[1]


class GovernanceTests(unittest.TestCase):
    def test_matrix(self):
        self.assertEqual(MATRIX["major"], "v1")
        self.assertEqual(MATRIX["schema"], "v1")
        self.assertEqual(MATRIX["status"], "candidate")
        self.assertEqual(MATRIX["entrypoints"], {"feature": "read-only", "release": "simulation", "main": "simulation"})
        self.assertEqual({p["example"] for p in MATRIX["profiles"]}, {"aws-ecs", "aws-lambda", "aws-python"})
        for row in MATRIX["profiles"]:
            root = ROOT / "examples" / row["example"]
            data = yaml.safe_load((root / "pipeline.yaml").read_bytes())
            result = prepare(root, "feature/compatibility")
            self.assertEqual(data["schema"], MATRIX["schema"])
            self.assertEqual(data["deployment"]["service"], row["service"])
            self.assertEqual(data["runtime"]["version"], MATRIX["tools"][row["language"]])
            self.assertEqual(data["infra"]["version"], MATRIX["tools"][row["engine"]])
            for key in ("arch", "kind", "language", "engine"):
                self.assertEqual(row[key], result[key])
        wf = yaml.safe_load((ROOT / ".github/workflows/feature.yml").read_bytes())
        for job in wf["jobs"].values():
            for step in job["steps"]:
                for option, tool in [("go-version", "go"), ("tofu_version", "opentofu"), ("terraform_version", "terraform"), ("python-version", "python")]:
                    if option in step.get("with", {}):
                        self.assertEqual(step["with"][option], MATRIX["tools"][tool])

    def test_major_preview(self):
        ok = dict(qualified=True, protected=True, approved=True)
        sha = "a" * 40
        refs = {"v1.2.0": sha, "v1": "b" * 40, "v1.1.9": "b" * 40}
        self.assertEqual(check_alias("v1.2.0", sha, refs, **ok), "eligible")
        for key in ok:
            with self.assertRaises(ValueError):
                check_alias("v1.2.0", sha, refs, **{**ok, key: False})
        for release in ("v2.0.0", "v1.3.0", "v1.2.0-rc1", "v1.1.9"):
            with self.assertRaises(ValueError):
                check_alias(release, sha, refs, **ok)
        with self.assertRaises(ValueError):
            check_alias("v1.2.0", sha, {**refs, "v1.3.0": "b" * 40}, **ok)
        self.assertEqual(refs["v1"], "b" * 40)

    def test_origin(self):
        env = dict(KIND="zip", ARCH="arm64", ZIP="a"*64, TREE="b"*40, HEAD_SHA="c"*40,
                   CONFIG="d"*64, LOCKS='{"go.sum":"' + "a"*64 + '"}', GITHUB_SHA="e"*40,
                   GITHUB_REPOSITORY_ID="42", GITHUB_RUN_ID="7", GITHUB_RUN_ATTEMPT="2",
                   GITHUB_EVENT_NAME="pull_request", GITHUB_WORKFLOW_SHA="e"*40,
                   PROFILE="root", CORE_SHA="f"*40)
        expected = manifest(env)
        workflow = ".github/workflows/check.yml"
        run = dict(status="completed", conclusion="success", event="pull_request", path=workflow,
                   repository={"id": 42}, id=7, run_attempt=2, head_sha="c"*40,
                   referenced_workflows=[dict(path="flowaxis-dev/core/.github/workflows/feature.yml@v1",
                                              sha="f"*40)])
        verify_run(expected.copy(), run, workflow=workflow, expected=expected)
        for key in expected:
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_run({**expected, key: "changed"}, run, workflow=workflow, expected=expected)
        for key in run:
            with self.subTest(key=key), self.assertRaises(ValueError):
                bad = {"repository": {"id": 99}, "referenced_workflows": []}.get(key, "changed")
                verify_run(expected, {**run, key: bad}, workflow=workflow, expected=expected)
        with self.assertRaises(ValueError):
            manifest({**env, "ZIP": ""})
