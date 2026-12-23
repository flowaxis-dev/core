import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "provenance.py"


class CheckoutTests(unittest.TestCase):
    """A caller pinned to an annotated tag reports the tag object as the workflow SHA."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "library"
        self.repo.mkdir()
        self.git("init", "-q")
        self.commit("first")
        self.other = self.git("rev-parse", "HEAD")
        self.git("tag", "-a", "-m", "old", "old")
        self.commit("second")
        self.head = self.git("rev-parse", "HEAD")
        self.git("tag", "-a", "-m", "release", "release")
        self.git("tag", "-a", "-m", "nested", "nested", "release")

    def git(self, *args):
        config = ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                  "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
        return subprocess.check_output(["git", *config, *args], cwd=self.repo, text=True).strip()

    def commit(self, text):
        (self.repo / "file").write_text(text)
        self.git("add", "file")
        self.git("commit", "-q", "-m", text)

    def run_script(self, core):
        output = self.tmp / "output"
        output.write_text("")
        env = dict(os.environ, KIND="zip", ARCH="arm64", ZIP="a"*64, TREE="b"*40, HEAD_SHA="c"*40,
                   CONFIG="d"*64, LOCKS='{"go.sum":"' + "a"*64 + '"}', GITHUB_SHA="e"*40,
                   GITHUB_REPOSITORY_ID="42", GITHUB_RUN_ID="7", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_EVENT_NAME="push", GITHUB_WORKFLOW_SHA="e"*40, PROFILE="root",
                   CORE_SHA=core, GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(self.tmp / "summary"))
        done = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.repo, env=env,
                              capture_output=True, text=True)
        return done, output.read_text()

    def test_accepts_the_checked_out_commit_and_its_tag_objects(self):
        for core in (self.head, self.git("rev-parse", "release"), self.git("rev-parse", "nested")):
            with self.subTest(core=core):
                done, output = self.run_script(core)
                self.assertEqual(done.returncode, 0, done.stderr)
                # The record keeps the SHA that GitHub reports in referenced_workflows.
                self.assertEqual(json.loads(output.removeprefix("record="))["core"], core)

    def test_rejects_anything_else(self):
        others = [self.other, self.git("rev-parse", "old"), self.git("rev-parse", "HEAD^{tree}"),
                  self.git("rev-parse", "HEAD:file"), "f"*40]
        for core in others:
            with self.subTest(core=core):
                done, output = self.run_script(core)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("library checkout mismatch", done.stderr)
                self.assertEqual(output, "")


if __name__ == "__main__":
    unittest.main()
