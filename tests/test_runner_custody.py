from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from integration.runner_custody import REPO, ROOT, context, decode, encode, issue, receive


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_EVENT_NAME="pull_request", GITHUB_REPOSITORY="flowaxis-dev/core",
                        GITHUB_REPOSITORY_ID=str(REPO), RUNNER_ENVIRONMENT="github-hosted",
                        GITHUB_WORKFLOW_REF="flowaxis-dev/core/.github/workflows/check.yml@refs/pull/1/merge",
                        GITHUB_REF="refs/pull/1/merge", REVIEWED_SHA="a"*40,
                        GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1")
        self.event = dict(pull_request=dict(number=1, head=dict(repo=dict(id=REPO)),
                                            base=dict(repo=dict(id=REPO), ref="release/0.1.0")))
        self.origin = self.resolve()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            entry = zipfile.ZipInfo("handler.py")
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, (ROOT / "app/handler.py").read_bytes())
        self.payload = buf.getvalue()

    def resolve(self, **changes):
        return context(dict(self.env, **changes), self.event, "a"*40, "b"*40)

    def produce(self):
        with tempfile.TemporaryDirectory() as tmp:
            return issue(self.origin, self.payload, Path(tmp), 100)

    def test_policy(self):
        for key in self.env:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.resolve(**{key: "wrong"})
        base = self.event["pull_request"]["base"]
        for ref in ("main", "release/2.10.0"):
            base["ref"] = ref
            self.assertEqual(self.resolve(), self.origin)
        for ref in ("release/2.1", "release/02.1.0", "release/2.1.0/x", "xmain", "feature/x"):
            base["ref"] = ref
            self.assertRaises(ValueError, self.resolve)
        base["ref"] = "main"
        self.event["pull_request"]["head"]["repo"]["id"] += 1
        self.assertRaises(ValueError, self.resolve)

    def test_refuse_before_signing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertRaises(ValueError, issue, self.origin, b"other", Path(tmp), 100)
            self.assertFalse(list(Path(tmp).iterdir()))
        for value in ("", "A"*16385, "***"):
            self.assertRaises(ValueError, decode, value)

    def test_cold_receive_and_no_overwrite(self):
        blob, control = self.produce()
        with tempfile.TemporaryDirectory() as tmp:
            args = self.origin, blob, control, Path(tmp), 101
            self.assertEqual(receive(*args), self.payload)
            self.assertRaises(FileExistsError, receive, *args)

    def test_reject_substitution_and_replay(self):
        blob, control = self.produce()
        other = json.loads(decode(self.produce()[1]))
        policy = json.loads(decode(control))
        policy["trusted_key"] = other["trusted_key"]
        for origin, data, pin in [
                (self.origin, encode(decode(blob) + b"extra"), control),
                (self.origin, blob, encode(json.dumps(policy).encode())),
                (replace(self.origin, attempt=2), blob, control),
                (replace(self.origin, run=124), blob, control)]:
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                receive(origin, data, pin, Path(tmp), 101)

    def test_runner_workflow(self):
        import yaml
        workflows = Path(".github/workflows")
        caller = yaml.safe_load((workflows / "check.yml").read_bytes())["jobs"]
        self.assertIn("custody", caller["flowaxis-merge"]["needs"])
        self.assertEqual(caller["custody"]["uses"],
                         "flowaxis-dev/core/.github/workflows/custody.yml@b8b74fde1c4914eee5b73ef7bf580d1682a19b39")
        workflow = yaml.safe_load((workflows / "custody.yml").read_bytes())
        jobs = workflow["jobs"]
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(jobs["relay"]["permissions"], {})
        self.assertEqual(workflow["env"]["REVIEWED_SHA"], "a001b236348a5f3c6766daa2e4561a076355821f")
        for name in ("issuer", "receive"):
            job = jobs[name]
            self.assertNotIn("permissions", job)
            checkout = job["steps"][0]["with"]
            self.assertEqual(checkout, {"ref": "${{ env.REVIEWED_SHA }}", "persist-credentials": False})
        self.assertEqual(jobs["receive"]["steps"][-1]["env"], {
            "BLOB": "${{ needs.relay.outputs.blob }}", "CONTROL": "${{ needs.issuer.outputs.control }}"})
