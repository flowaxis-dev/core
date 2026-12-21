"""Synthetic merge events. Build the public Lambda fixture only in the selected phase."""
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml
from lambda_mock import MockLambda
from package_go import phase
from package_python import package
from plan_mock import MockState
from tools.feature import prepare
from tools.provenance import fingerprint
from tools.promotion_mock import Merge, Promotion, ROLES
from tools.validate_pipeline import validate

ROOT = Path(__file__).resolve().parents[1] / "examples/aws-lambda"


class Scenario(unittest.TestCase):
    root = ROOT

    def setUp(self):
        self.off = (self.root / "pipeline.yaml").read_bytes()
        self.source = prepare(self.root, "feature/example")
        self.config = validate(self.off)
        self.config["aws"]["hom"] = {
            "enabled": True, "account": "111111111111", "region": "us-east-1",
            "roles": ROLES, "lambda": {"function-name": "example-api-hom"},
        }
        self.on = yaml.safe_dump(self.config).encode()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        state = MockState(self.workspace / "simulation.db")
        self.addCleanup(state.close)
        self.flow = Promotion(state)
        self.approve = Mock(return_value=True)
        self.build = Mock(side_effect=self.package)
        tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        locks = fingerprint(self.source['locks'])
        self.release = Merge("feature/example", "release/1.2.3", "a" * 40, "b" * 40, tree, locks,
                             "core@" + revision, True, False, True, "success")
        self.main = replace(self.release, source=self.release.target, target="main",
                            head=self.release.revision, revision=revision)

    def package(self, env):
        path = self.workspace / f"{env}.zip"
        if self.config["runtime"]["language"] == "python":
            package(self.root / "app", path)
            return path
        phase(self.root / self.source["test"]["working-directory"], "test", self.source["test"], self.workspace / f"{env}.jsonl")
        phase(self.root / self.source["build"]["working-directory"], "build", self.source["build"], path)
        return path

    def start(self, raw=None):
        return self.flow.release(self.release, self.on if raw is None else raw, self.build, self.approve, 1)

    def finish(self, raw=None, now=2):
        return self.flow.main(self.main, self.on if raw is None else raw, self.build, self.approve, now, self.workspace)


class ReleaseTests(Scenario):
    def test_off_only_previews_and_reuses_pr(self):
        with patch("tools.promotion_mock.Delivery", side_effect=AssertionError):
            self.assertEqual(self.start(self.off)[0], "create")
            self.assertEqual(self.start(self.off)[0], "reuse")
        self.build.assert_not_called()
        self.approve.assert_not_called()
        self.assertFalse(self.flow.services)
        self.assertFalse(self.flow.serial)

    def test_seed_unmerged_fork_and_bad_source(self):
        for change in (dict(created=0), dict(merged="false"), dict(same_repository=1),
                       dict(created=True), dict(merged=False), dict(same_repository=False),
                       dict(checks="cancelled"), dict(source="main"), dict(target="release/01.2.3")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.flow.release(replace(self.release, **change), self.on, self.build, self.approve, 1)
        self.build.assert_not_called()
        self.assertFalse(self.flow.pending)

    def test_failed_replacement_invalidates_previous(self):
        self.start(self.off)
        self.release = replace(self.release, revision="c" * 40, checks="failure")
        with self.assertRaises(ValueError):
            self.start(self.off)
        self.assertFalse(self.flow.pending)

    def test_hom_failure_blocks_pr(self):
        self.approve.return_value = False
        with self.assertRaisesRegex(ValueError, "plan denied"):
            self.start()
        self.assertFalse(self.flow.pending)
        self.assertFalse(self.flow.serial)
        self.assertNotIn("prod", self.flow.services)

    def test_hom_readback_required(self):
        with patch.object(MockLambda, "readback", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.start()
        self.assertFalse(self.flow.pending)


class MainTests(Scenario):
    def test_promotes_exact_zip_once_and_tags_integrated_sha(self):
        _, candidate = self.start()
        self.assertEqual(self.finish(), "v1.2.3")
        self.build.assert_called_once_with("hom")
        self.assertEqual(self.flow.tags, {"v1.2.3": self.main.revision})
        self.assertEqual(self.flow.serial, {"hom": "1", "prod": "1"})
        hom, prod = (self.flow.services[k] for k in ("hom", "prod"))
        self.assertNotEqual(hom.identity, prod.identity)
        self.assertEqual(prod.versions[prod.alias].checksum, candidate.artifact)
        self.assertEqual(list(hom.publisher.objects.values()), list(prod.publisher.objects.values()))
        with self.assertRaises(ValueError):
            self.finish()

    def test_without_hom_builds_only_in_main(self):
        self.start(self.off)
        self.finish(self.off)
        self.build.assert_called_once_with("prod")
        self.assertEqual(list(self.flow.services), ["prod"])
        self.assertEqual(self.flow.tags["v1.2.3"], self.main.revision)

    def test_rejects_stale_or_ineligible_merge(self):
        self.start(self.off)
        original = self.main
        for change in (dict(source="feature/api"), dict(target="dev/api"), dict(merged=False),
                       dict(created=0), dict(merged="false"), dict(same_repository=1),
                       dict(created=True), dict(same_repository=False), dict(head="c" * 40),
                       dict(tree="d" * 40), dict(executor="other"), dict(locks="changed"),
                       dict(checks="skipped")):
            self.main = replace(original, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.finish(self.off)
        self.main = original
        with self.assertRaises(ValueError):
            self.finish(self.on)
        with self.assertRaises(ValueError):
            self.finish(self.off, now=61)
        with self.assertRaises(ValueError):
            self.finish(self.off, now=0)
        self.build.assert_not_called()
        self.assertFalse(self.flow.tags)

    def test_immutable_tag(self):
        self.start(self.off)
        self.flow.tags["v1.2.3"] = "original"
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.finish(self.off)
        self.assertEqual(self.flow.tags["v1.2.3"], "original")
        self.build.assert_not_called()

    def test_tampered_hom_artifact(self):
        self.start()
        hom = self.flow.services["hom"]
        receipt = hom.versions[hom.alias]
        hom.publisher.objects[receipt.key, receipt.version] = b"changed"
        with self.assertRaises(ValueError):
            self.finish()
        self.assertNotIn("prod", self.flow.services)
        self.assertFalse(self.flow.tags)

    def test_prod_denial_and_retry(self):
        self.start(self.off)
        self.approve.side_effect = [True, False]
        with self.assertRaisesRegex(ValueError, "promotion denied"):
            self.finish(self.off)
        self.assertFalse(self.flow.tags)
        self.assertIsNone(self.flow.services["prod"].alias)
        with self.assertRaisesRegex(ValueError, "replayed delivery"):
            self.finish(self.off)
        self.build.assert_called_once_with("prod")

    def test_uncertain_prod_readback_no_tag(self):
        self.start(self.off)
        with patch.object(MockLambda, "readback", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.finish(self.off)
        self.assertFalse(self.flow.tags)


class PythonReleaseTests(ReleaseTests):
    root = ROOT.parent / "aws-python"

    def test_noncanonical_package(self):
        path = self.package("hom")
        path.write_bytes(path.read_bytes() + b"unexpected")
        self.build.side_effect = None
        self.build.return_value = path
        with self.assertRaisesRegex(ValueError, "noncanonical"):
            self.start()
        self.assertFalse(self.flow.pending)
        self.assertFalse(self.flow.services)


class PythonMainTests(MainTests):
    root = ROOT.parent / "aws-python"
