from datetime import datetime, timedelta, timezone
from hashlib import sha256
import sqlite3
import tempfile
from pathlib import Path
import unittest

from tools.provenance import manifest, verify_pair


class CrossRunTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, tzinfo=timezone.utc)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.push = self.observation(True)
        self.pull = self.observation(False)

    def observation(self, push):
        revision = ("c" if push else "d") * 40
        record = manifest(dict(
            KIND="zip", ARCH="amd64", ZIP=sha256(b"package").hexdigest(), TREE="b"*40,
            HEAD_SHA="c"*40, CONFIG="d"*64, LOCKS='{"file":"' + "a"*64 + '"}',
            GITHUB_SHA=revision, GITHUB_REPOSITORY_ID="42", GITHUB_RUN_ID="7" if push else "8",
            GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="push" if push else "pull_request",
            GITHUB_WORKFLOW_SHA=revision, PROFILE="examples/basic", CORE_SHA="f"*40))
        run = dict(status="completed", conclusion="success", event=record["event"],
                   path=".github/workflows/" + ("pilot" if push else "check") + ".yml",
                   repository={"id": 42}, head_repository={"id": 42}, id=record["run"],
                   run_attempt=1, head_sha="c"*40, created_at=self.now.isoformat(),
                   referenced_workflows=[dict(path="flowaxis-dev/core/.github/workflows/feature.yml",
                                              sha="f"*40)])
        return record, run, record.copy()

    def check(self, artifact=b"package"):
        return verify_pair(self.push, self.pull, ledger=self.db, artifact=artifact, now=self.now)

    def test_persistent_replay(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "ledger"
        self.db = sqlite3.connect(path)
        self.assertEqual(len(self.check()), 64)
        self.db.close()
        self.db = sqlite3.connect(path)
        self.addCleanup(self.db.close)
        with self.assertRaisesRegex(ValueError, "replay"):
            self.check()
        self.push[0]["run"] = self.push[2]["run"] = self.push[1]["id"] = 9
        with self.assertRaisesRegex(ValueError, "replay"):
            self.check()
        self.assertEqual(self.db.execute("SELECT count(*) FROM evidence").fetchone()[0], 2)

    def test_expiry_and_bytes(self):
        with self.assertRaises(ValueError):
            self.check(b"changed")
        for delta in (-25, 1):
            self.push[1]["created_at"] = (self.now + timedelta(hours=delta)).isoformat()
            with self.assertRaises(ValueError):
                self.check()

    def test_origin(self):
        for field, bad in (("head_repository", {"id": 99}), ("run_attempt", 2),
                           ("conclusion", "failure"), ("path", "other")):
            self.pull = self.observation(False)
            self.pull[1][field] = bad
            with self.assertRaises(ValueError):
                self.check()

    def test_cross_run_drift(self):
        for key in ("tree", "config", "locks", "profile", "arch"):
            self.pull = self.observation(False)
            self.pull[0][key] = self.pull[2][key] = "changed"
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check()
