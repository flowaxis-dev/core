from pathlib import Path
import re
import unittest

import yaml
from tools.provenance import MATRIX

# Internal flowaxis-dev references use immutable major tags (vN, protected by the
# immutable-version-tags ruleset) or a full commit; third-party actions need a full commit.
INTERNAL = r"^flowaxis-dev/[A-Za-z0-9._-]+(/[^@\s]+)?@(v[1-9][0-9]*|[0-9a-f]{40})$"
THIRD_PARTY = r"@[0-9a-f]{40}$"


def pin(ref):
    return INTERNAL if ref.startswith("flowaxis-dev/") else THIRD_PARTY


class WorkflowTests(unittest.TestCase):
    def test_pin_patterns(self):
        sha = "a" * 40
        for ref in ("flowaxis-dev/core/.github/workflows/review.yml@v1", "flowaxis-dev/iac-terraform@v12",
                    "flowaxis-dev/iac-terraform@" + sha, "actions/checkout@" + sha):
            self.assertRegex(ref, pin(ref))
        for ref in ("flowaxis-dev/core/.github/workflows/review.yml@main", "flowaxis-dev/iac-terraform@release/0.1.0",
                    "flowaxis-dev/iac-terraform@v1.0.0", "flowaxis-dev/iac-terraform@v0", "flowaxis-dev/iac-terraform@latest",
                    "flowaxis-dev/iac-terraform@v1-beta", "actions/checkout@v4", "actions/checkout@main"):
            self.assertNotRegex(ref, pin(ref))

    def test_feature_permissions_and_refs(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/feature.yml").read_text()
        workflow = yaml.safe_load(text)
        self.assertEqual(workflow["permissions"], {"contents": "read", "pull-requests": "read"})
        for job in workflow["jobs"].values():
            self.assertNotIn("permissions", job)
            self.assertIn("timeout-minutes", job)
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], pin(step["uses"]))
                if step.get("uses", "").startswith("flowaxis-dev/iac-terraform@"):
                    self.assertEqual(step["uses"].split("@")[1], MATRIX["adapters"]["iac-terraform"])
                    self.assertEqual(step["with"]["reviewed-example"], "true")
                if step.get("uses", "").startswith("actions/checkout@"):
                    options = step["with"]
                    self.assertFalse(options["persist-credentials"])
                    if "repository" in options:
                        name = options["repository"].split("/")[1]
                        expected = "${{ job.workflow_sha }}" if name == "core" else MATRIX["adapters"][name]
                        self.assertEqual(options["ref"], expected)
                    else:
                        self.assertEqual(options["ref"], "${{ github.sha }}")

    def test_feature_caches(self):
        root = Path(__file__).resolve().parents[1] / ".github/workflows"
        jobs = yaml.safe_load((root / "feature.yml").read_text())["jobs"]
        caches = {name: [s for s in job["steps"] if s.get("uses", "").startswith("actions/cache")]
                  for name, job in jobs.items()}
        self.assertEqual({k for k, v in caches.items() if v}, {"source", "build", "test"})
        contract, = caches["source"]
        for part in ("pipeline.yaml", "tools/feature.py", "tools/validate_pipeline.py", "contracts/**", "py312.lock"):
            self.assertIn(part, contract["with"]["key"])
        self.assertNotIn("restore-keys", contract["with"])
        # The job that produces the artifact never restores compiled objects.
        self.assertEqual([s["with"]["path"] for s in caches["build"]], ["~/go/pkg/mod"])
        modules, compiled = caches["test"]
        self.assertTrue(modules["uses"].startswith("actions/cache/restore@"))
        self.assertEqual(compiled["with"]["path"], "~/.cache/go-build")
        self.assertNotEqual(compiled["with"]["key"], caches["build"][0]["with"]["key"])

    def test_simulations_are_read_only(self):
        root = Path(__file__).resolve().parents[1] / ".github"
        checks = yaml.safe_load((root / "workflows/check.yml").read_text())["jobs"]
        job = checks["delivery-simulation"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertEqual(checks[job["needs"]]["with"]["fixture"], "examples/aws-lambda")
        steps = {step["id"]: step for step in job["steps"] if "id" in step}
        self.assertEqual(steps["declared"]["env"]["FEATURE_RECORD"], "${{ needs.lambda-feature.outputs.evidence }}")
        self.assertEqual(steps["origin"]["env"]["GO_DIGEST"], "${{ steps.declared.outputs.digest }}")
        tofu, = [s for s in job["steps"] if s.get("uses", "").startswith("opentofu/setup-opentofu@")]
        self.assertRegex(tofu["uses"], r"@[0-9a-f]{40}$")
        self.assertEqual(tofu["with"], {"tofu_version": MATRIX["tools"]["opentofu"], "tofu_wrapper": False})
        self.assertIn("release-simulation", checks["main-simulation"]["needs"])
        for name in ("release", "main"):
            job = checks[name + "-simulation"]
            self.assertEqual(job["permissions"], {"contents": "read"})
            self.assertEqual(job["uses"], f"./.github/workflows/{name}.yml")
            workflow = yaml.load((root / f"workflows/{name}.yml").read_text(), Loader=yaml.BaseLoader)
            self.assertEqual(list(workflow["on"]), ["workflow_call"])
            self.assertEqual(workflow["permissions"], {"contents": "read"})
            self.assertNotIn("permissions", workflow["jobs"]["simulate"])
        setup = yaml.safe_load((root / "actions/simulation/action.yml").read_text())
        for step in setup["runs"]["steps"]:
            if "uses" in step:
                self.assertRegex(step["uses"], pin(step["uses"]))
            if "with" in step and "repository" in step["with"]:
                self.assertFalse(step["with"]["persist-credentials"])
                self.assertRegex(step["with"]["ref"], r"^[0-9a-f]{40}$")
                name = step["with"]["repository"].split("/")[1]
                self.assertEqual(step["with"]["ref"], MATRIX["adapters"][name])

    def test_only_internal_lambda_transfers_one_raw_zip(self):
        root = Path(__file__).resolve().parents[1] / ".github/workflows"
        build = yaml.safe_load((root / "feature.yml").read_text())["jobs"]["build"]["steps"]
        stage, upload = build[-2:]
        for condition in ("github.repository_id == '1500091493'", "github.event_name == 'pull_request'",
                          "github.event.pull_request.head.repo.id == 1500091493",
                          "startsWith(github.base_ref, 'release/')", "inputs.fixture == 'examples/aws-lambda'",
                          "needs.source.outputs.language == 'go'", "needs.source.outputs.kind == 'zip'",
                          "needs.source.outputs.arch == 'arm64'"):
            self.assertIn(condition, stage["if"])
        self.assertNotIn("||", stage["if"])
        self.assertEqual(stage["id"], "transfer")
        self.assertEqual(upload["if"], "steps.transfer.outcome == 'success'")
        self.assertRegex(upload["uses"], r"^actions/upload-artifact@[a-f0-9]{40}$")
        name = "lambda-${{ github.run_id }}-${{ github.run_attempt }}.zip"
        self.assertEqual(upload["with"], {"path": "${{ runner.temp }}/" + name, "archive": False,
                                          "if-no-files-found": "error", "retention-days": 7, "overwrite": False})
        steps = yaml.safe_load((root / "check.yml").read_text())["jobs"]["delivery-simulation"]["steps"]
        download, = [s for s in steps if s.get("uses", "").startswith("actions/download-artifact@")]
        self.assertRegex(download["uses"], r"@[a-f0-9]{40}$")
        self.assertEqual(download["if"], "needs.lambda-feature.result == 'success'")
        self.assertEqual(download["with"], {"name": name, "path": "${{ runner.temp }}/feature-zip",
                                            "skip-decompress": True, "digest-mismatch": "error"})
        self.assertLess(steps.index(download), next(i for i, s in enumerate(steps) if s.get("id") == "declared"))


class RunnerTests(unittest.TestCase):
    """A free label could send a job with credentials to a self-hosted machine."""

    def test_every_job_takes_the_runner_from_a_closed_list(self):
        expression = """${{ contains(fromJSON('["ubuntu-24.04", "ubuntu-24.04-arm"]'), inputs.runner) && inputs.runner || '' }}"""
        found = set()
        for path in (Path(__file__).resolve().parents[1] / ".github/workflows").glob("*.yml"):
            workflow = yaml.load(path.read_text(encoding="utf-8"), yaml.BaseLoader)
            if "workflow_call" not in workflow["on"] or path.stem == "custody":
                continue
            found.add(path.stem)
            runner = workflow["on"]["workflow_call"]["inputs"]["runner"]
            self.assertEqual((runner["type"], runner["default"]), ("string", "ubuntu-24.04"), path.name)
            self.assertEqual({job["runs-on"] for job in workflow["jobs"].values()}, {expression}, path.name)
        self.assertEqual(found, {"feature", "flow", "main", "release", "review", "target"})
