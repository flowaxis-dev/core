import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import yaml

from tools.resolve_target import ACTIONS, resolve

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/delivery/pipeline.yaml"
MAIN, RELEASE = "refs/heads/main", "refs/heads/release/1.2.0"


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.data = yaml.safe_load(EXAMPLE.read_bytes())

    def resolve(self, ref=MAIN, action="terraform"):
        return resolve(yaml.safe_dump(self.data).encode(), ref, action)

    def test_the_branch_decides_the_environment(self):
        for ref, name, account in ((MAIN, "prod", "222222222222"), (RELEASE, "sandbox", "111111111111")):
            found = self.resolve(ref)
            self.assertEqual((found["environment"], found["account"]), (name, account))

    def test_other_branches_never_deliver(self):
        for ref in ("refs/heads/feature/x", "refs/heads/release", "refs/heads/release/", "refs/tags/main",
                    "refs/pull/1/merge", "refs/heads/main2", "refs/heads/main\n", ""):
            with self.subTest(ref), self.assertRaisesRegex(ValueError, "only main"):
                self.resolve(ref)

    def test_the_prefix_replaces_the_roles(self):
        found = self.resolve()
        self.assertEqual((found["prefix"], found["app"], found["project"]), ("fx", "example-api", "example-api"))
        self.assertFalse([key for key in found if key.endswith(("-role", "-bucket"))])

    def test_operations(self):
        expected = {"lambda-deploy": ("true", "apply"), "terraform-plan": ("false", "plan"), "terraform": ("false", "apply")}
        for action in ACTIONS:
            found = self.resolve(action=action)
            self.assertEqual((found["publish"], found["operation"], found["destroy"]), (*expected[action], "false"))

    def test_destroy(self):
        self.data["infra"]["destroy"] = True
        self.assertEqual(self.resolve()["operation"], "destroy")
        plan = self.resolve(action="terraform-plan")
        self.assertEqual((plan["operation"], plan["destroy"]), ("plan", "true"))
        with self.assertRaisesRegex(ValueError, "nothing was published"):
            self.resolve(action="lambda-deploy")

    def test_disabled_sandbox_reveals_no_target(self):
        self.data["aws"]["sandbox"]["enabled"] = False
        self.assertEqual(self.resolve(RELEASE), {"enabled": "false", "environment": "sandbox"})
        self.assertEqual(self.resolve()["enabled"], "true")

    def test_unsupported(self):
        with self.assertRaisesRegex(ValueError, "unknown action"):
            self.resolve(action="destroy")
        with self.assertRaisesRegex(ValueError, "schema v2"):
            resolve((ROOT / "examples/aws-lambda/pipeline.yaml").read_bytes(), MAIN, "terraform")
        self.data["infra"]["engine"] = "terraform"
        with self.assertRaisesRegex(ValueError, "OpenTofu"):
            self.resolve()

    def test_workflow_exposes_every_output(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/target.yml").read_bytes())
        outputs = set(self.resolve())
        self.assertEqual(set(workflow["jobs"]["target"]["outputs"]), outputs)
        self.assertEqual(set(workflow[True]["workflow_call"]["outputs"]), outputs)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, config = Path(tmp) / "out", Path(tmp) / "pipeline.yaml"
            self.data["infra"]["destroy"] = True
            config.write_text(yaml.safe_dump(self.data))
            command = [sys.executable, "-B", str(ROOT / "tools/resolve_target.py")]
            for ref, path, action, code, message in (
                    (RELEASE, EXAMPLE, "terraform", 0, "TARGET=ENABLED"), (RELEASE, ROOT / "README.md", "terraform", 1, "TARGET=INVALID"),
                    (MAIN, config, "lambda-deploy", 1, "TARGET=REFUSED"), ("refs/heads/x", EXAMPLE, "terraform", 1, "TARGET=REFUSED")):
                out.write_text("")
                env = {**os.environ, "GITHUB_OUTPUT": str(out), "GITHUB_REF": ref}
                done = subprocess.run([*command, str(path), action], env=env, capture_output=True, text=True)
                self.assertEqual((done.returncode, (done.stderr or done.stdout).strip()), (code, message))
                self.assertEqual("account=111111111111\n" in out.read_text(), code == 0)


class ExampleWorkflowTests(unittest.TestCase):
    """The caller that repositories copy, against the outputs that target.yml really has."""

    def setUp(self):
        self.jobs = yaml.safe_load((ROOT / "examples/delivery/workflow.yml").read_text(encoding="utf-8"))
        self.target = yaml.safe_load((ROOT / ".github/workflows/target.yml").read_text(encoding="utf-8"))

    def test_the_run_asks_only_for_the_action(self):
        inputs = self.jobs[True]["workflow_dispatch"]["inputs"]
        self.assertEqual(list(inputs), ["action"])
        self.assertEqual(tuple(inputs["action"]["options"]), ACTIONS)

    def test_the_caller_uses_outputs_that_exist(self):
        used = set(re.findall(r"needs\.target\.outputs\.([a-z-]+)", yaml.safe_dump(self.jobs["jobs"])))
        self.assertLessEqual(used, set(self.target[True]["workflow_call"]["outputs"]))
        self.assertIn("destroy", used)

    def test_workflows_are_pinned_and_a_failed_publish_stops_the_deploy(self):
        for name, job in self.jobs["jobs"].items():
            self.assertRegex(job["uses"], r"^flowaxis-dev/[a-z-]+/\.github/workflows/[a-z-]+\.yml@v[0-9]+$", name)
        deploy = self.jobs["jobs"]["deploy"]
        self.assertEqual(deploy["needs"], ["target", "publish"])
        self.assertIn("needs.publish.result == 'skipped' && needs.target.outputs.publish == 'false'", deploy["if"])


if __name__ == "__main__":
    unittest.main()
