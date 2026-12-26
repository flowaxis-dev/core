import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from tools.release_tag import Refused, create, wanted

ROOT = Path(__file__).resolve().parents[1]
SHA, OLD = "a" * 40, "b" * 40


def event(head="release/1.2.0", title="Release 1.2.0", **changes):
    pull = {"merged": True, "title": title, "merge_commit_sha": SHA, "base": {"ref": "main", "repo": {"id": 1}},
            "head": {"ref": head, "repo": {"id": 1}}}
    pull.update(changes)
    return {"action": "closed", "pull_request": pull}


class Repository:
    """Answers like the three GitHub requests of the tool."""

    def __init__(self, **tags):
        self.tags = {name.replace("_", "."): sha for name, sha in tags.items()}

    def __call__(self, *arguments):
        if arguments[0] == "--paginate":
            return "".join(f"refs/tags/{name}\n" for name in self.tags)
        if arguments[0] == "-X":
            ref, sha = (arguments[i].partition("=")[2] for i in (4, 6))
            self.tags[ref.removeprefix("refs/tags/")] = sha
            return "{}"
        return json.dumps({"sha": self.tags[arguments[0].rpartition("/")[2]]})


class WantedTests(unittest.TestCase):
    def test_the_branch_names_the_version(self):
        for title in ("Release/1.2.0", "release: billing", "release: v1", "x release: v9.0.0", "release: v9.0.0; id", "release: v01.0.0"):
            expected = "v1" if title == "release: v1" else "v1.2.0"
            self.assertEqual(wanted(event(title=title)), (expected, SHA), title)

    def test_the_title_may_name_another(self):
        for title, tag in (("release: v8.1.0", "v8.1.0"), ("Release: V9", "v9"), (" release: v2.0.0 ", "v2.0.0")):
            self.assertEqual(wanted(event("release/0.1.0", title)), (tag, SHA))

    def test_only_a_merged_release_of_the_same_repository(self):
        fork = event()
        fork["pull_request"]["head"]["repo"] = None
        for changed in (event(merged=False), event("feature/x", "release: v2.0.0"), event("release/next"), event("release/01.2.0"),
                        event(base={"ref": "release/1.2.0", "repo": {"id": 1}}), event(**{"head": "release/1.2.0", "base": {"ref": "main", "repo": {"id": 2}}}),
                        fork, {**event(), "action": "opened"}):
            self.assertIsNone(wanted(changed), changed)
        with self.assertRaises(Refused):
            wanted(event(merge_commit_sha=None))


class CreateTests(unittest.TestCase):
    def test_a_new_version_is_created_once(self):
        repository = Repository(v1_1_0=OLD, vnext=OLD)
        self.assertEqual(create("x/y", "v1.2.0", SHA, repository), "created")
        self.assertEqual(repository.tags["v1.2.0"], SHA)
        self.assertEqual(create("x/y", "v1.2.0", SHA, repository), "unchanged")
        self.assertEqual(create("x/y", "v0.1.0", SHA, Repository()), "created")

    def test_used_and_older_versions_are_refused(self):
        repository = Repository(v8=OLD, v8_1_0=OLD, v10_0_0=OLD)
        before = copy.copy(repository.tags)
        for tag, message in (("v8.1.0", "already exists"), ("v0.1.0", "not newer than v10.0.0"), ("v9.0.0", "not newer"), ("v10", "not newer")):
            with self.assertRaisesRegex(Refused, message):
                create("x/y", tag, SHA, repository)
        self.assertEqual(repository.tags, before)
        self.assertEqual(create("x/y", "v11", SHA, repository), "created")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log, gh = tmp / "log", tmp / "gh"
            gh.write_text(f'#!/bin/sh\necho "$@" >> {log}\ncase "$2" in --paginate) echo refs/tags/$TAGS;; esac\n')
            gh.chmod(0o755)
            for tags, title, code, text in (("v1.1.0", "x", 0, "Tag v1.2.0 created on " + SHA), ("v3.0.0", "x", 1, "::error::v1.2.0 is not newer than v3.0.0. Use a new branch release/X.Y.Z for the next version")):
                log.write_text("")
                (tmp / "event").write_text(json.dumps(event(title=title)))
                env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "TAGS": tags, "GITHUB_REPOSITORY": "x/y",
                       "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
                done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/release_tag.py")], env=env, capture_output=True, text=True)
                self.assertEqual((done.returncode, (done.stdout + done.stderr).strip()), (code, text))
                self.assertEqual("-X POST repos/x/y/git/refs -f ref=refs/tags/v1.2.0 -f sha=" + SHA in log.read_text(), code == 0)


class WorkflowTests(unittest.TestCase):
    def test_only_the_tag_job_writes_and_the_code_of_the_caller_stays_out(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/tag.yml").read_text())
        self.assertEqual(workflow["permissions"], {})
        job, = workflow["jobs"].values()
        self.assertEqual(job["permissions"], {"contents": "write"})
        self.assertEqual(job["steps"][0]["with"], {"repository": "${{ job.workflow_repository }}", "ref": "${{ job.workflow_sha }}",
                                                   "persist-credentials": False})
        self.assertNotIn("${{", job["steps"][1]["run"])

    def test_core_and_consumers_call_it_the_same_way(self):
        own, example = (yaml.safe_load((ROOT / path).read_text()) for path in
                        (".github/workflows/release-tag.yml", "examples/delivery/release-tag.yml"))
        self.assertRegex(example["jobs"]["tag"].pop("uses"), r"^flowaxis-dev/core/\.github/workflows/tag\.yml@v[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(own["jobs"]["tag"].pop("uses"), "./.github/workflows/tag.yml")
        self.assertEqual(own, example)


if __name__ == "__main__":
    unittest.main()
