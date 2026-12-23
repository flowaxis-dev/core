import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.feature import prepare

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/aws-lambda"


class ContractCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "src"
        shutil.copytree(EXAMPLE, self.root)
        self.cache = Path(temp.name) / "contract.json"

    def run_contract(self):
        return prepare(self.root, "feature/cache", self.cache)

    def test_size_limit_matches_validator(self):
        from tools.validate_pipeline import MAX_BYTES
        self.assertIn("st_size > %d" % MAX_BYTES, (EXAMPLE.parents[1] / "tools/feature.py").read_text())

    def test_hit_matches_cold_run(self):
        cold = self.run_contract()
        self.assertTrue(self.cache.is_file())
        self.assertEqual(self.run_contract(), cold)

    def test_changed_pipeline_is_validated_again(self):
        self.run_contract()
        (self.root / "pipeline.yaml").write_bytes(b"schema: nope\n")
        with self.assertRaises(Exception):
            self.run_contract()

    def test_corrupt_entry_is_replaced(self):
        cold = self.run_contract()
        for bad in (b"not json", b"[]", json.dumps({"data": {}}).encode()):
            self.cache.write_bytes(bad)
            self.assertEqual(self.run_contract(), cold)

    def test_source_checks_run_on_a_hit(self):
        first = self.run_contract()
        (self.root / "app/go.sum").write_bytes(b"changed\n")
        self.assertNotEqual(self.run_contract()["locks"], first["locks"])
        (self.root / "app/go.mod").unlink()
        with self.assertRaises(ValueError):
            self.run_contract()


if __name__ == "__main__":
    unittest.main()
