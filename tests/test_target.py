import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import yaml

from tools.resolve_target import SERVICES, resolve

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/delivery/pipeline.yaml"
SITE = ROOT / "examples/delivery/site-pipeline.yaml"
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
        for action in SERVICES["lambda"]:
            found = self.resolve(action=action)
            self.assertEqual((found["publish"], found["operation"], found["destroy"]), (*expected[action], "false"))

    def test_destroy(self):
        self.data["infra"]["destroy"] = True
        self.assertEqual(self.resolve()["operation"], "destroy")
        plan = self.resolve(action="terraform-plan")
        self.assertEqual((plan["operation"], plan["destroy"]), ("plan", "true"))
        with self.assertRaisesRegex(ValueError, "nothing was published"):
            self.resolve(action="lambda-deploy")

    def test_static_site(self):
        self.data = yaml.safe_load(SITE.read_bytes())
        expected = {"site-deploy": ("true", "false", "apply"), "site-rollback": ("false", "true", "apply"),
                    "terraform-plan": ("false", "false", "plan"), "terraform": ("false", "false", "apply")}
        self.assertEqual(tuple(expected), SERVICES["static-site"])
        for action, result in expected.items():
            found = self.resolve(action=action)
            self.assertEqual((found["publish"], found["rollback"], found["operation"]), result)
            self.assertEqual((found["service"], found["app"], found["output-directory"]), ("static-site", "example-web", "dist/example-web/browser"))
        self.data["infra"]["destroy"] = True
        for action in ("site-deploy", "site-rollback"):
            with self.assertRaisesRegex(ValueError, "nothing was published"):
                self.resolve(action=action)

    def test_each_environment_has_its_own_build_variables(self):
        self.assertEqual(self.resolve()["build-env"], "{}")  # a function has none
        self.data = yaml.safe_load(SITE.read_bytes())
        for ref, address in ((RELEASE, "https://sandbox.example.com"), (MAIN, "https://www.example.com")):
            self.assertEqual(json.loads(self.resolve(ref)["build-env"]), {"PUBLIC_SITE_URL": address})
        self.data["aws"]["prod"]["static-site"]["build-env"] = {"PUBLIC_B": "\u00e9 $(x) \"'", "PUBLIC_A": "1"}
        found = self.resolve()["build-env"]
        self.assertEqual(list(json.loads(found).items()), [("PUBLIC_A", "1"), ("PUBLIC_B", "\u00e9 $(x) \"'")])
        self.assertTrue(found.isascii() and found.isprintable())
        del self.data["aws"]["prod"]["static-site"]["build-env"]
        self.assertEqual(self.resolve()["build-env"], "{}")

    def test_each_service_has_its_own_actions(self):
        for file, actions in ((EXAMPLE, ("site-deploy", "site-rollback")), (SITE, ("lambda-deploy",))):
            for action in actions:
                with self.subTest(action), self.assertRaisesRegex(ValueError, "is not an action of"):
                    resolve(file.read_bytes(), MAIN, action)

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


class ActionTests(unittest.TestCase):
    """The step does the same as the job of target.yml."""

    def setUp(self):
        self.action = yaml.safe_load((ROOT / ".github/actions/target/action.yml").read_bytes())
        self.workflow = yaml.safe_load((ROOT / ".github/workflows/target.yml").read_bytes())
        self.python, self.target = self.action["runs"]["steps"]

    def test_the_contract_is_the_one_of_the_workflow(self):
        call = self.workflow[True]["workflow_call"]
        self.assertEqual({name: (item.get("required", False), item.get("default")) for name, item in self.action["inputs"].items()},
                         {name: (item.get("required", False), item.get("default")) for name, item in call["inputs"].items()
                          if name != "runner"})  # a step uses the runner of its job
        self.assertEqual({name: item["value"] for name, item in self.action["outputs"].items()},
                         self.workflow["jobs"]["target"]["outputs"])

    def test_the_python_is_pinned_and_leaves_the_caller_alone(self):
        self.assertIn(self.python["uses"], [step.get("uses") for step in self.workflow["jobs"]["target"]["steps"]])
        self.assertEqual(self.python["with"], {"python-version": "3.12", "update-environment": False})
        self.assertNotIn("${{", self.target["run"])  # inputs reach the shell only as variables

    def run_step(self, config="pipeline.yaml", ref=RELEASE, action="terraform", status=0):
        """Run the real shell. Only the network is replaced: curl, and pip inside the Python of the step."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name, body in (("curl", 'cat > "$TMP_DIR/stdin"; printf "%s\\n" "$@" > "$TMP_DIR/args"\n'
                                        'while [ "$1" != --output ]; do shift; done\ncp "$SOURCE" "$2"; exit "$STATUS"'),
                               ("python", 'if [ "$1" = -m ]; then printf "%s\\n" "$@" > "$TMP_DIR/pip"; exit; fi\n'
                                          'unset PYTHONPATH; exec "$REAL_PYTHON" "$@"')):
                (tmp / name).write_text("#!/bin/bash\n" + body + "\n")
                (tmp / name).chmod(0o755)
            (tmp / "out").touch()
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "TMP_DIR": str(tmp), "SOURCE": str(EXAMPLE),
                   "STATUS": str(status), "REAL_PYTHON": sys.executable, "PYTHON": str(tmp / "python"),
                   "ACTION_PATH": str(ROOT / ".github/actions/target"), "ACTION": action, "CONFIG": config,
                   "TOKEN": "secret-token", "RUNNER_TEMP": str(tmp), "GITHUB_OUTPUT": str(tmp / "out"), "GITHUB_REF": ref,
                   "GITHUB_SHA": "a" * 40, "GITHUB_REPOSITORY": "example/api", "GITHUB_API_URL": "https://api.example.com"}
            done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", self.target["run"]],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(list(tmp.glob("flowaxis-target.*")), [])
            self.assertNotIn("secret-token", done.stdout + done.stderr)
            read = {name: (tmp / name).read_text() if (tmp / name).exists() else "" for name in ("args", "stdin", "pip", "out")}
            return done, read

    def test_reads_the_commit_of_the_run_and_returns_the_same_outputs(self):
        done, read = self.run_step("apps/api/pipeline.yaml")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "TARGET=ENABLED"), done.stderr)
        self.assertEqual(dict(line.split("=", 1) for line in read["out"].splitlines()),
                         resolve(EXAMPLE.read_bytes(), RELEASE, "terraform"))
        self.assertIn(f"https://api.example.com/repos/example/api/contents/apps/api/pipeline.yaml?ref={'a' * 40}\n", read["args"])
        self.assertNotIn("secret-token", read["args"])  # other processes can see arguments
        self.assertIn("Bearer secret-token", read["stdin"])
        self.assertIn("--require-hashes\n", read["pip"])
        self.assertIn("ci-linux-py312.lock", read["pip"])

    def test_fails_closed(self):
        for change, message in (({"config": "../../other/repo"}, "plain path"), ({"config": "a?ref=main"}, "plain path"),
                                ({"config": "/etc/passwd"}, "plain path"), ({"config": ""}, "plain path"),
                                ({"config": "a\nb"}, "plain path"), ({"status": 22}, "contents: read"),
                                ({"ref": "refs/heads/feature/x"}, "only main"), ({"action": "destroy"}, "unknown action")):
            with self.subTest(change):
                done, read = self.run_step(**change)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(message, done.stdout)
                self.assertEqual(read["out"], "")

    def test_the_documented_job_feeds_the_example_workflow(self):
        text = (ROOT / "docs/pipeline-v2.md").read_text(encoding="utf-8").split("## Target as a step", 1)[1]
        job = yaml.safe_load(text.split("```yaml\n", 1)[1].split("```", 1)[0])["target"]
        example = (ROOT / "examples/delivery/workflow.yml").read_text(encoding="utf-8")
        self.assertEqual(set(job["outputs"]), set(re.findall(r"needs\.target\.outputs\.([a-z-]+)", example)))
        for name, value in job["outputs"].items():
            self.assertEqual(value, self.action["outputs"][name]["value"])
        self.assertEqual(job["permissions"], {"contents": "read"})


class ExampleWorkflowTests(unittest.TestCase):
    """The caller that repositories copy, against the outputs that target.yml really has."""

    FILE, SERVICE, VERSION = "workflow.yml", "lambda", r"v[0-9]+"

    def setUp(self):
        self.jobs = yaml.safe_load((ROOT / "examples/delivery" / self.FILE).read_text(encoding="utf-8"))
        self.target = yaml.safe_load((ROOT / ".github/workflows/target.yml").read_text(encoding="utf-8"))

    def test_the_run_asks_only_for_the_action(self):
        inputs = self.jobs[True]["workflow_dispatch"]["inputs"]
        self.assertEqual(list(inputs), ["action"])
        self.assertEqual(tuple(inputs["action"]["options"]), SERVICES[self.SERVICE])

    def test_the_caller_uses_outputs_that_exist(self):
        used = set(re.findall(r"needs\.target\.outputs\.([a-z-]+)", yaml.safe_dump(self.jobs["jobs"])))
        self.assertLessEqual(used, set(self.target[True]["workflow_call"]["outputs"]))
        self.assertIn("destroy", used)

    def test_workflows_are_pinned_and_a_failed_publish_stops_the_deploy(self):
        for name, job in self.jobs["jobs"].items():
            self.assertRegex(job["uses"], r"^flowaxis-dev/[a-z-]+/\.github/workflows/[a-z-]+\.yml@" + self.VERSION + "$", name)
        deploy = self.jobs["jobs"]["deploy"]
        self.assertEqual(deploy["needs"], ["target", "publish"])
        self.assertIn("needs.publish.result == 'skipped' && needs.target.outputs.publish == 'false'", deploy["if"])


class SiteWorkflowTests(ExampleWorkflowTests):
    # The major tags are older than static sites.
    FILE, SERVICE, VERSION = "site-workflow.yml", "static-site", r"v[0-9]+\.[0-9]+\.[0-9]+"

    def test_the_site_reaches_every_workflow(self):
        jobs = self.jobs["jobs"]
        self.assertIn("/site-publish.yml@", jobs["publish"]["uses"])
        self.assertIn("output-directory", jobs["publish"]["with"])
        self.assertEqual(jobs["publish"]["with"]["build-env"], "${{ needs.target.outputs.build-env }}")
        for name in ("plan", "deploy"):
            self.assertEqual(jobs[name]["with"]["service"], "${{ needs.target.outputs.service }}")
        self.assertEqual(jobs["deploy"]["with"]["rollback"], "${{ needs.target.outputs.rollback == 'true' }}")


if __name__ == "__main__":
    unittest.main()
