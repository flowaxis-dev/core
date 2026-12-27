import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml
from tools.feature import prepare
from tools.gate import DEVELOPMENT, check, preview
from tools.release_flow import CHANGE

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

    def test_branches_of_the_release_flow(self):
        workflows = EXAMPLES.parent / ".github/workflows"
        route = re.search(r'GITHUB_HEAD_REF" =~ (\^\(\(.+\$) \]\]', (workflows / "review.yml").read_text())[1]
        triggers = yaml.load((EXAMPLES / "delivery/release-flow.yml").read_text(), yaml.BaseLoader)["on"]["push"]["branches"]
        accepted = [name.replace("**", "api") for name in triggers if not name.startswith("release/")]
        for name in accepted:
            with self.subTest(branch=name):
                self.assertTrue(CHANGE.fullmatch(name) and DEVELOPMENT.fullmatch(name) and re.fullmatch(route, name))
        for name in ("main", "release/1.0.0", "feat", "chore/", "claude", "docs/api", "xfeat/api"):
            with self.subTest(branch=name):
                self.assertFalse(CHANGE.fullmatch(name) or DEVELOPMENT.fullmatch(name) or re.fullmatch(route, name))

    def test_dependabot_has_its_own_rule(self):
        for name in ("dependabot/github_actions/x-1.2", "dependabot/npm_and_yarn/a"):
            self.assertTrue(DEVELOPMENT.fullmatch(name))
            self.assertFalse(CHANGE.fullmatch(name))
        self.assertFalse(DEVELOPMENT.fullmatch("dependabot/") or DEVELOPMENT.fullmatch("dependabot"))

    def test_routes_of_the_workflows(self):
        """Runs the first step of both workflows, as the runner does."""
        bot, own, release = "dependabot[bot]", "x/y", "release/1.2.0"
        change, update = "feature/api", "dependabot/github_actions/flowaxis-1"
        cases = (  # base, head, author, repository of the head, review, feature
            (release, change, "someone", own, True, True),
            (release, update, bot, own, True, True),
            (release, update, "someone", own, False, False),
            (release, update, "dependabot", own, False, False),
            (release, update, bot, "fork/y", False, False),
            (release, "dependabot/", bot, own, False, False),
            (release, "docs/api", bot, own, False, True),  # Feature refuses this name in tools/feature.py
            ("main", update, bot, own, False, True),  # and main with an active sandbox too
            ("main", release, "someone", own, True, True),
            ("main", release, "someone", "fork/y", False, True),
            ("main", change, "someone", own, False, True),
            ("develop", update, bot, own, False, False),
        )
        for index, (file, job) in enumerate((("review.yml", "safeguards"), ("feature.yml", "source"))):
            workflow = yaml.load((EXAMPLES.parent / ".github/workflows" / file).read_text(), yaml.BaseLoader)
            step = workflow["jobs"][job]["steps"][0]
            self.assertEqual(step["env"]["AUTHOR"], "${{ github.event.pull_request.user.login }}")
            self.assertEqual(step["env"]["SOURCE"], "${{ github.event.pull_request.head.repo.full_name }}")
            for base, head, author, source, *expected in cases:
                env = {"PATH": os.environ["PATH"], "GITHUB_EVENT_NAME": "pull_request", "EVENT": "pull_request", "FIXTURE": "",
                       "GITHUB_REF": "refs/pull/1/merge", "GITHUB_REPOSITORY": own, "GITHUB_BASE_REF": base,
                       "GITHUB_HEAD_REF": head, "AUTHOR": author, "SOURCE": source}
                done = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True)
                with self.subTest(file=file, base=base, head=head, author=author, source=source):
                    self.assertEqual(done.returncode == 0, expected[index])

    def test_main_needs_an_inactive_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(EXAMPLES / "aws-lambda", Path(tmp) / "consumer")
            config = root / "pipeline.yaml"
            self.assertFalse(prepare(root, "feat/api", base="main")["sandbox"])  # v1 with hom off
            data = yaml.safe_load((EXAMPLES / "delivery/pipeline.yaml").read_text())
            config.write_text(yaml.safe_dump(data))
            self.assertTrue(prepare(root, "feat/api", base="release/0.1.0")["sandbox"])
            with self.assertRaisesRegex(ValueError, "sandbox"):
                prepare(root, "feat/api", base="main")
            data["aws"]["sandbox"] = {"enabled": False}
            config.write_text(yaml.safe_dump(data))
            for base in ("", "main", "release/0.1.0"):
                self.assertFalse(prepare(root, "feat/api", base=base)["sandbox"])
        self.assertEqual(preview([], [], "feat/api", "main"), {"target": "main", "preview": "create"})

    def test_site_needs_a_lockfile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(EXAMPLES / "aws-static-site", Path(tmp) / "consumer")
            fields = prepare(root, "feature/web")
            self.assertEqual(set(fields["locks"]), {"app/package.json", "app/package-lock.json"})
            self.assertEqual((fields["language"], fields["build"]["output"]), ("node", "dist/site/browser"))
            (root / "app/package-lock.json").unlink()
            with self.assertRaisesRegex(ValueError, "missing module"):
                prepare(root, "feature/web")

    def test_a_site_builds_with_the_variables_of_its_next_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(EXAMPLES / "aws-static-site", Path(tmp) / "consumer")
            config = root / "pipeline.yaml"
            data = yaml.safe_load((EXAMPLES / "delivery/site-pipeline.yaml").read_text())
            config.write_text(yaml.safe_dump(data))
            self.assertEqual(prepare(root, "feature/web")["build-env"], {"PUBLIC_SITE_URL": "https://sandbox.example.com"})
            data["aws"]["sandbox"]["enabled"] = False
            config.write_text(yaml.safe_dump(data))
            self.assertEqual(prepare(root, "feature/web")["build-env"], {"PUBLIC_SITE_URL": "https://www.example.com"})
        self.assertEqual(prepare(EXAMPLES / "aws-lambda", "feature/api")["build-env"], {})
        workflow = yaml.safe_load((EXAMPLES.parent / ".github/workflows/feature.yml").read_text())
        self.assertEqual(workflow["jobs"]["source"]["outputs"]["build-env"], "${{ steps.contract.outputs.build-env }}")
        using = [(job, step["name"]) for job, body in workflow["jobs"].items() for step in body["steps"] if "build-env" in str(step.get("env"))]
        self.assertEqual(using, [("build", "Build the site")])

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
