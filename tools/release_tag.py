"""Create the version tag of a release that was merged into main. It never moves or deletes a tag."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

NUMBER = r"(?:0|[1-9][0-9]*)"
BRANCH = re.compile(rf"release/({NUMBER}\.{NUMBER}\.{NUMBER})")
TITLE = re.compile(rf"release: (v[1-9][0-9]*|v{NUMBER}\.{NUMBER}\.{NUMBER})", re.IGNORECASE)
TAG = re.compile(rf"v({NUMBER})(?:\.({NUMBER})\.({NUMBER}))?")


class Refused(ValueError):
    """A message that is safe to print."""


def version(tag):
    match = TAG.fullmatch(tag)
    return tuple(int(part or 0) for part in match.groups()) if match else None


def wanted(event):
    """(tag, commit) of a merged release, or None. The title may name the version; the branch does otherwise."""
    pull = event["pull_request"]
    branch = BRANCH.fullmatch(pull["head"]["ref"])
    if (event["action"] != "closed" or pull["merged"] is not True or pull["base"]["ref"] != "main" or not branch
            or (pull["head"]["repo"] or {}).get("id") != pull["base"]["repo"]["id"]):
        return None
    if not re.fullmatch("[0-9a-f]{40}", pull["merge_commit_sha"] or ""):
        raise Refused("the merge commit is unknown")
    title = TITLE.fullmatch(pull["title"].strip())
    return title[1].lower() if title else "v" + branch[1], pull["merge_commit_sha"]


def api(*arguments):
    done = subprocess.run(["gh", "api", *arguments], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise Refused("GitHub refused the request: " + " ".join(done.stderr.split())[:200])
    return done.stdout


def versions(repository, call=api):
    """Every version tag, by name."""
    tags = call("--paginate", f"repos/{repository}/git/matching-refs/tags/v", "--jq", ".[].ref").split()
    return {name: version(name) for name in (ref.removeprefix("refs/tags/") for ref in tags) if version(name)}


def create(repository, tag, commit, call=api):
    """Return created or unchanged. A version that is in use or not newer is refused, because tags are permanent."""
    found = versions(repository, call)
    if tag in found:
        if json.loads(call(f"repos/{repository}/commits/{tag}"))["sha"] == commit:
            return "unchanged"
        raise Refused(f"{tag} already exists on another commit. Use a new branch release/X.Y.Z for the next version")
    if found and version(tag) <= max(found.values()):
        latest = max(found, key=found.get)
        raise Refused(f"{tag} is not newer than {latest}. Use a new branch release/X.Y.Z for the next version")
    call("-X", "POST", f"repos/{repository}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={commit}")
    return "created"


def main():
    result = wanted(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()))
    if not result:
        print("Not a merge of release/X.Y.Z into main, so there is no tag")
        return
    tag, commit = result
    line = f"Tag {tag} {create(os.environ['GITHUB_REPOSITORY'], tag, commit)} on {commit}"
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(line + "\n")


if __name__ == "__main__":
    try:
        main()
    except Refused as reason:
        sys.exit(f"::error::{reason}")
