from pathlib import Path
import re
import unittest

import yaml
from tools.provenance import MATRIX


class WorkflowTests(unittest.TestCase):
    def test_feature_permissions_and_refs(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/feature.yml").read_text()
        workflow = yaml.safe_load(text)
        self.assertEqual(workflow["permissions"], {"contents": "read", "pull-requests": "read"})
        for job in workflow["jobs"].values():
            self.assertNotIn("permissions", job)
            self.assertIn("timeout-minutes", job)
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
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
                self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
            if "with" in step and "repository" in step["with"]:
                self.assertFalse(step["with"]["persist-credentials"])
                self.assertRegex(step["with"]["ref"], r"^[0-9a-f]{40}$")
                name = step["with"]["repository"].split("/")[1]
                self.assertEqual(step["with"]["ref"], MATRIX["adapters"][name])
