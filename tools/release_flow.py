"""Open the pull requests of the flow: feature to release/X.Y.Z, then release/X.Y.Z to main. It never merges."""
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote

if __package__:
    from tools.release_tag import BRANCH, Refused, api, version, versions
else:
    from release_tag import BRANCH, Refused, api, version, versions

CHANGE = re.compile(r"(?:feature|dev|fix)/.+|fix")
HINT = (". Allow GitHub Actions to create pull requests in the Actions settings of the organization and the repository, "
        "or set the secret FLOW_TOKEN")


class Repository:
    def __init__(self, name, call=api):
        self.name, self.call = name, call

    def get(self, path, *options):
        return self.call(*options, f"repos/{self.name}/{path}")

    def ahead(self, base, head):
        """Whether head has commits that base does not have."""
        return json.loads(self.get(f"compare/{quote(base, safe='')}...{quote(head, safe='')}"))["ahead_by"] > 0

    def releases(self):
        refs = self.call("--paginate", f"repos/{self.name}/git/matching-refs/heads/release", "--jq", ".[].ref").split()
        return [match[1] for match in (BRANCH.fullmatch(ref.removeprefix("refs/heads/")) for ref in refs) if match]

    def latest(self):
        return max(versions(self.name, self.call).values(), default=None)

    def open_release(self, branch):
        """The lowest release that is newer than the latest tag. Without one, the next version starts from main."""
        latest = self.latest()
        waiting = sorted((version("v" + name), name) for name in self.releases() if latest is None or version("v" + name) > latest)
        if waiting:
            return "release/" + waiting[0][1]
        major, minor, patch = latest or (0, 0, 0)
        name = f"release/{major}.{minor}.{patch + 1}" if latest and branch.startswith("fix") else f"release/{major}.{minor + 1}.0"
        sha = json.loads(self.get("git/ref/heads/main"))["object"]["sha"]
        try:
            self.call("-X", "POST", f"repos/{self.name}/git/refs", "-f", f"ref=refs/heads/{name}", "-f", f"sha={sha}")
        except Refused as reason:
            if "already exists" not in str(reason):  # another run was faster
                raise
        return name

    def waiting(self, head):
        """The open pull request of the branch, in words."""
        owner = self.name.partition("/")[0]
        found = json.loads(self.get(f"pulls?state=open&head={quote(owner + ':' + head, safe='')}"))
        return found and f"{head} already has pull request #{found[0]['number']} into {found[0]['base']['ref']}"

    def open_pull(self, head, base, title, body):
        try:
            made = json.loads(self.call("-X", "POST", f"repos/{self.name}/pulls", "-f", f"title={title}", "-f", f"head={head}",
                                        "-f", f"base={base}", "-f", f"body={body}"))
        except Refused as reason:
            raise Refused(f"{reason}{HINT if 'not permitted' in str(reason) else ''}") from None
        return f"Opened pull request #{made['number']}, {head} into {base}"


def advance(event, repository):
    """The step that follows a push. Returns what was done."""
    if event.get("deleted") or not event["ref"].startswith("refs/heads/"):
        return "Nothing to do"
    head = event["ref"].removeprefix("refs/heads/")
    release = BRANCH.fullmatch(head)
    if not release and not CHANGE.fullmatch(head):
        return f"{head} is not feature/**, dev/**, fix/** or release/X.Y.Z"
    if not repository.ahead("main", head):
        return f"{head} has nothing that main does not have"
    if waiting := repository.waiting(head):
        return waiting
    if release:
        tag, latest = "v" + release[1], repository.latest()
        if latest and version(tag) <= latest:
            return f"{head} is not newer than the latest tag, so it has no pull request into main"
        return repository.open_pull(head, "main", f"release: {tag}", f"Opened by the FlowAxis flow. The merge creates the tag `{tag}`.")
    base = repository.open_release(head)
    if not repository.ahead(base, head):
        return f"{head} has nothing that {base} does not have"
    title = ((event.get("head_commit") or {}).get("message") or head).strip().splitlines()[0][:120]
    return repository.open_pull(head, base, title, f"Opened by the FlowAxis flow. After the merge, `{base}` gets a pull request into `main`.")


def main():
    line = advance(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), Repository(os.environ["GITHUB_REPOSITORY"]))
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(line + "\n")


if __name__ == "__main__":
    try:
        main()
    except Refused as reason:
        sys.exit(f"::error::{reason}")
