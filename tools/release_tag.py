"""Create the version tag and the GitHub Release of a release that was merged into main. It never moves or deletes a tag."""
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

TEMPLATE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)*")
UPDATE = """> [!IMPORTANT]
> **This version needs a manual UPDATE of the access stack.** The template of the stack changed since the version before.
> The merge does not touch the AWS account: update the stack by hand, as the documentation of this repository says.

"""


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


def api(*arguments, token=None):
    done = subprocess.run(["gh", "api", *arguments], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                          env={**os.environ, "GH_TOKEN": token} if token else None)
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


def before(tag, found):
    """The version tag that precedes this one, or None."""
    return max((name for name in found if found[name] < version(tag)), key=found.get, default=None)


def missing(reason):
    return "HTTP 404" in str(reason)


def stack_changed(repository, template, tag, commit, call=api):
    """Whether the template of the access stack differs from the version before. Without a template, never."""
    if not template:
        return False
    if not TEMPLATE.fullmatch(template):
        raise Refused("access-template is not the path of a file in the repository")

    def blob(ref):
        return json.loads(call(f"repos/{repository}/contents/{template}?ref={ref}"))["sha"]

    try:
        current = blob(commit)
    except Refused as reason:
        raise Refused("access-template is not a file of this version") if missing(reason) else reason from None
    previous = before(tag, versions(repository, call))
    if not previous:
        return True
    try:
        return blob(previous) != current
    except Refused as reason:
        if missing(reason):
            return True
        raise


def publish(repository, tag, update, call=api):
    """Publish the Release of an existing tag. One that exists stays as it is, because a person may have edited it."""
    try:
        call(f"repos/{repository}/releases/tags/{tag}")
        return "unchanged"
    except Refused as reason:
        if not missing(reason):
            raise
    previous = before(tag, versions(repository, call))
    since = ("-f", f"previous_tag_name={previous}") if previous else ()
    notes = json.loads(call("-X", "POST", f"repos/{repository}/releases/generate-notes", "-f", f"tag_name={tag}", *since))["body"]
    name = tag + (" - manual UPDATE of the access stack" if update else "")
    # The limit keeps the text below the size of one argument of a command.
    body = (UPDATE if update else "") + notes[:30000]
    call("-X", "POST", f"repos/{repository}/releases", "-f", f"tag_name={tag}", "-f", f"name={name}", "-f", f"body={body}")
    return "created"


def main():
    result = wanted(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()))
    if not result:
        print("Not a merge of release/X.Y.Z into main, so there is no tag")
        return
    tag, commit = result
    repository = os.environ["GITHUB_REPOSITORY"]
    # Before the tag, because a wrong path must not leave a version without its notice.
    update = stack_changed(repository, os.environ.get("ACCESS_TEMPLATE", ""), tag, commit)
    line = f"Tag {tag} {create(repository, tag, commit)} on {commit}"
    try:
        line += f". Release {publish(repository, tag, update)}"
    except Refused as reason:
        raise Refused(f"{line}, but there is no Release yet. Run this job again. {reason}") from None
    line += ", with a manual UPDATE of the access stack" if update else ""
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(line + "\n")


if __name__ == "__main__":
    try:
        main()
    except Refused as reason:
        sys.exit(f"::error::{reason}")
