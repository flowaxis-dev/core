import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from tools.release_tag import Refused, create, publish, stack_changed, wanted

ROOT = Path(__file__).resolve().parents[1]
SHA, OLD = "a" * 40, "b" * 40


def event(head="release/1.2.0", title="Release 1.2.0", **changes):
    pull = {"merged": True, "title": title, "merge_commit_sha": SHA, "base": {"ref": "main", "repo": {"id": 1}},
            "head": {"ref": head, "repo": {"id": 1}}}
    pull.update(changes)
    return {"action": "closed", "pull_request": pull}


class Repository:
    """Answers like the GitHub requests of the tool. files maps a tag or commit to the blob of the template."""

    def __init__(self, **tags):
        self.tags = {name.replace("_", "."): sha for name, sha in tags.items()}
        self.releases, self.files, self.asked = {}, {}, []

    def __call__(self, *arguments):
        path = next(a for a in arguments if a.startswith("repos/")).removeprefix("repos/x/y/")
        fields = dict(a.split("=", 1) for a in arguments if "=" in a and not a.startswith("repos/"))
        if path == "releases/generate-notes":
            self.asked.append(fields)
            return json.dumps({"name": fields["tag_name"], "body": "* a change by @someone"})
        if path == "releases":
            self.releases[fields["tag_name"]] = fields
            return "{}"
        if path.startswith("releases/tags/"):
            if path.rpartition("/")[2] not in self.releases:
                raise Refused("GitHub refused the request: gh: Not Found (HTTP 404)")
            return "{}"
        if path.startswith("contents/"):
            name, _, ref = path.removeprefix("contents/").partition("?ref=")
            if (name, ref) not in self.files:
                raise Refused("GitHub refused the request: gh: Not Found (HTTP 404)")
            return json.dumps({"sha": self.files[name, ref]})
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
        """The whole run, with a stub of gh: the tag first and then the Release."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log, gh = tmp / "log", tmp / "gh"
            gh.write_text(f'#!/bin/sh\necho "$@" >> {log}\ncase "$*" in *--paginate*) echo refs/tags/$TAGS;; '
                          '*releases/tags/*) echo "gh: Not Found (HTTP 404)" >&2; exit 1;; '
                          '*contents/*v1.1.0*) echo \'{"sha": "1"}\';; *contents/*) echo \'{"sha": "2"}\';; '
                          '*generate-notes*) echo \'{"body": "notes"}\';; esac\n')
            gh.chmod(0o755)
            for tags, title, code, text in (("v1.1.0", "x", 0, "Tag v1.2.0 created on " + SHA + ". Release created, with a manual UPDATE of the access stack"), ("v3.0.0", "x", 1, "::error::v1.2.0 is not newer than v3.0.0. Use a new branch release/X.Y.Z for the next version")):
                log.write_text("")
                (tmp / "event").write_text(json.dumps(event(title=title)))
                env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "TAGS": tags, "ACCESS_TEMPLATE": "cfn/access.yaml", "GITHUB_REPOSITORY": "x/y",
                       "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
                done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/release_tag.py")], env=env, capture_output=True, text=True)
                self.assertEqual((done.returncode, (done.stdout + done.stderr).strip()), (code, text))
                self.assertEqual("-X POST repos/x/y/git/refs -f ref=refs/tags/v1.2.0 -f sha=" + SHA in log.read_text(), code == 0)
                self.assertEqual("-X POST repos/x/y/releases -f tag_name=v1.2.0" in log.read_text(), code == 0)

    def test_a_tag_without_its_release_asks_for_another_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            gh = tmp / "gh"
            gh.write_text('#!/bin/sh\ncase "$*" in *releases*) echo "gh: Server Error (HTTP 500)" >&2; exit 1;; esac\n')
            gh.chmod(0o755)
            (tmp / "event").write_text(json.dumps(event()))
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "x/y",
                   "GITHUB_EVENT_PATH": str(tmp / "event"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
            done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/release_tag.py")], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 1)
            self.assertRegex(done.stderr, "Tag v1.2.0 created on a+, but there is no Release yet. Run this job again.*HTTP 500")


class ReleaseTests(unittest.TestCase):
    TEMPLATE = "cfn/access/bootstrap-access.yaml"

    def setUp(self):
        self.repository = Repository(v1_1_0=OLD, v1_2_0=SHA, v2=OLD, vnext=OLD)

    def files(self, before, after):
        self.repository.files = {(self.TEMPLATE, ref): sha for ref, sha in (("v1.1.0", before), (SHA, after)) if sha}

    def changed(self):
        return stack_changed("x/y", self.TEMPLATE, "v1.2.0", SHA, self.repository)

    def test_the_notes_start_at_the_version_before(self):
        self.assertEqual(publish("x/y", "v1.2.0", False, self.repository), "created")
        self.assertEqual(self.repository.asked, [{"tag_name": "v1.2.0", "previous_tag_name": "v1.1.0"}])
        self.assertEqual(self.repository.releases["v1.2.0"], {"tag_name": "v1.2.0", "name": "v1.2.0", "body": "* a change by @someone"})

    def test_the_first_version_has_no_version_before(self):
        repository = Repository(v0_1_0=SHA)
        publish("x/y", "v0.1.0", False, repository)
        self.assertEqual(repository.asked, [{"tag_name": "v0.1.0"}])

    def test_a_manual_update_comes_first_and_is_in_the_title(self):
        publish("x/y", "v1.2.0", True, self.repository)
        release = self.repository.releases["v1.2.0"]
        self.assertEqual(release["name"], "v1.2.0 - manual UPDATE of the access stack")
        self.assertTrue(release["body"].startswith("> [!IMPORTANT]\n> **This version needs a manual UPDATE of the access stack.**"))
        self.assertTrue(release["body"].endswith("\n\n* a change by @someone"))

    def test_an_existing_release_stays(self):
        self.repository.releases["v1.2.0"] = {"body": "edited by a person"}
        self.assertEqual(publish("x/y", "v1.2.0", True, self.repository), "unchanged")
        self.assertEqual(self.repository.releases, {"v1.2.0": {"body": "edited by a person"}})

    def test_another_refusal_is_not_a_missing_release(self):
        def refuse(*_):
            raise Refused("GitHub refused the request: gh: Server Error (HTTP 500)")
        with self.assertRaisesRegex(Refused, "HTTP 500"):
            publish("x/y", "v1.2.0", False, refuse)

    def test_only_a_changed_template_needs_the_update(self):
        for before, after, expected in (("1", "1", False), ("1", "2", True), (None, "2", True)):
            self.files(before, after)
            self.assertIs(self.changed(), expected)
        self.assertIs(stack_changed("x/y", "", "v1.2.0", SHA, self.repository), False)

    def test_a_wrong_template_path_is_refused(self):
        self.files("1", None)
        with self.assertRaisesRegex(Refused, "access-template"):
            self.changed()
        for path in ("../x", "/x", "a?ref=b", "a b", "a/../b"):
            with self.assertRaisesRegex(Refused, "access-template"):
                stack_changed("x/y", path, "v1.2.0", SHA, self.repository)

    def test_the_workflow_passes_the_template(self):
        flow = yaml.load((ROOT / ".github/workflows/flow.yml").read_text(), yaml.BaseLoader)
        self.assertEqual(flow["on"]["workflow_call"]["inputs"]["access-template"]["default"], "")
        self.assertEqual(flow["jobs"]["tag"]["steps"][-1]["env"]["ACCESS_TEMPLATE"], "${{ inputs.access-template }}")


if __name__ == "__main__":
    unittest.main()
