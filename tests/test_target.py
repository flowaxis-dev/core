import copy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import yaml

from tools.resolve_target import resolve

ROOT = Path(__file__).resolve().parents[1]


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.data = yaml.safe_load((ROOT / "examples/aws-lambda/pipeline.yaml").read_bytes())
        self.hom = {"enabled": False, **copy.deepcopy(self.data["aws"]["prod"]), "account": "111111111111"}
        self.data["aws"]["hom"] = self.hom

    def resolve(self, environment):
        return resolve(yaml.safe_dump(self.data).encode(), environment)

    def test_disabled_hom_reveals_no_target(self):
        self.assertEqual(self.resolve("hom"), {"enabled": "false"})

    def test_prod_with_a_disabled_hom(self):
        found = self.resolve("prod")
        self.assertEqual((found["enabled"], found["account"], found["app"]),
                         ("true", "222222222222", "example-api-prod"))
        self.assertEqual(found["apply-role"], "flowaxis-example-apply")

    def test_enabled_hom(self):
        self.hom["enabled"] = True
        self.assertEqual(self.resolve("hom")["account"], "111111111111")

    def test_shared_account(self):
        self.hom["account"] = self.data["aws"]["prod"]["account"]
        with self.assertRaisesRegex(ValueError, "separate accounts"):
            self.resolve("prod")

    def test_unknown_environment(self):
        with self.assertRaises(ValueError):
            self.resolve("dev")

    def test_other_services(self):
        with self.assertRaisesRegex(ValueError, "Lambda"):
            resolve((ROOT / "examples/aws-ecs/pipeline.yaml").read_bytes(), "prod")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            command = [sys.executable, "-B", str(ROOT / "tools/resolve_target.py")]
            env = {**os.environ, "GITHUB_OUTPUT": str(out)}
            done = subprocess.run([*command, str(ROOT / "examples/aws-lambda/pipeline.yaml"), "hom"], env=env,
                                  capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, "TARGET=DISABLED"))
            self.assertEqual(out.read_text(), "enabled=false\n")
            done = subprocess.run([*command, str(ROOT / "README.md"), "prod"], env=env,
                                  capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr.strip()), (1, "TARGET=INVALID"))


if __name__ == "__main__":
    unittest.main()
