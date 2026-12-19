from pathlib import Path
import re
import unittest

import yaml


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
                if step.get("uses", "").startswith("actions/checkout@"):
                    options = step["with"]
                    self.assertFalse(options["persist-credentials"])
                    if "repository" in options:
                        self.assertTrue(re.fullmatch("[a-f0-9]{40}", options["ref"]))
                        name = options["repository"].split("/")[1]
                        self.assertIn(f'"{name}":"{options["ref"]}"', text)
                    else:
                        self.assertEqual(options["ref"], "${{ github.sha }}")
