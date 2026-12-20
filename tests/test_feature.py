from pathlib import Path
import shutil
import tempfile
import unittest

from tools.feature import prepare
from tools.gate import check, preview

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class FeatureTests(unittest.TestCase):
    def test_routes(self):
        for fixture, kind in [("aws-lambda", "zip"), ("aws-ecs", "oci")]:
            result = prepare(EXAMPLES / fixture, "feature/api")
            self.assertEqual(result["kind"], kind)
            self.assertIn("app/go.mod", result["locks"])
            self.assertEqual(result["test"]["working-directory"], "app")
        with self.assertRaises(ValueError):
            prepare(EXAMPLES / "aws-lambda", "main")

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(EXAMPLES / "aws-ecs", Path(tmp) / "consumer")
            (root / "app/Dockerfile").rename(root / "app/other")
            with self.assertRaisesRegex(ValueError, "Dockerfile"):
                prepare(root, "fix")
            config = root / "pipeline.yaml"
            config.write_text(config.read_text().replace("opentofu", "terraform"))
            with self.assertRaisesRegex(ValueError, "version"):
                prepare(root, "dev/api")

    def test_required_results(self):
        for kind, docker in [("zip", "skipped"), ("oci", "success")]:
            results = dict(source="success", build="success", test="success", docker=docker)
            check(kind, results)
            for job in results:
                for status in ("cancelled", "failure", "skipped", "success"):
                    if status != results[job]:
                        with self.assertRaises(ValueError):
                            check(kind, {**results, job: status})

    def test_invalid_release_versions(self):
        for version in ("01.2.3", "1.02.3", "1.2.03", "1.2.\u0663", "1.2.3-rc"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                preview(["release/" + version], [], "feature/api")

    def test_target(self):
        first, second = "release/0.1.0", "release/0.2.0"
        head = "feature/api"
        for choices in ([], [first, second]):
            with self.assertRaises(ValueError):
                preview(choices, [], head)
        self.assertEqual(preview([first], [], head)["preview"], "create")
        self.assertEqual(preview([first, second], [{"head": head, "base": second}], head, second)["preview"], "reuse")

    def test_python_contract(self):
        from jsonschema import ValidationError
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(EXAMPLES / "aws-python", Path(tmp) / "consumer")
            fields = prepare(root, "feature/python")
            self.assertEqual(set(fields["locks"]), {"app/handler.py", "infra/main.tf"})
            config = root / "pipeline.yaml"
            raw = config.read_text()
            for before, after in [("3.12", "3.11"), ("terraform", "opentofu"), ("1.13.5", "1.13.4"),
                                  ("coverage: false", "coverage: true"), ("zip", "oci"),
                                  ("working-directory: app", "working-directory: app/sub")]:
                config.write_text(raw.replace(before, after))
                with self.subTest(value=after), self.assertRaises(ValidationError):
                    prepare(root, "feature/python")
