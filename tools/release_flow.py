"""Open the pull requests of the flow: feature to release/X.Y.Z, then release/X.Y.Z to main. It never merges."""
import base64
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

CHANGE = re.compile(r"(?:feature|feat|dev|fix|chore|claude)/.+|fix")
DEPENDABOT = re.compile(r"dependabot/.+")
OPENED = "Opened by the FlowAxis flow."
READY = " It is a draft: mark it as ready for review to run the checks that wait for that, then merge it."
NO_DRAFTS = "Draft pull requests are not supported"
HINT = ". Give the GitHub App of the flow the permission Pull requests write and accept the change in its installation"


def as_app(*arguments):
    """A request of the GitHub App. GitHub holds the checks of a pull request that GITHUB_TOKEN opens, so it never does."""
    token = os.environ.get("APP_TOKEN")
    if not token:
        raise Refused("the token of the GitHub App is missing")
    return api(*arguments, token=token)


class Repository:
    def __init__(self, name, call=api, write_pull=as_app, draft_release=False):
        self.name, self.call, self.write_pull, self.draft_release = name, call, write_pull, draft_release

    def get(self, path, *options):
        return self.call(*options, f"repos/{self.name}/{path}")

    def ahead(self, base, head):
        """Whether head has commits that base does not have."""
        return json.loads(self.get(f"compare/{quote(base, safe='')}...{quote(head, safe='')}"))["ahead_by"] > 0

    def exists(self, branch):
        return f"refs/heads/{branch}" in self.call(f"repos/{self.name}/git/matching-refs/heads/{quote(branch)}", "--jq", ".[].ref").split()

    def releases(self):
        refs = self.call("--paginate", f"repos/{self.name}/git/matching-refs/heads/release", "--jq", ".[].ref").split()
        return [match[1] for match in (BRANCH.fullmatch(ref.removeprefix("refs/heads/")) for ref in refs) if match]

    def latest(self):
        return max(versions(self.name, self.call).values(), default=None)

    def sandbox(self, branch):
        """Whether pipeline.yaml on the branch has an active sandbox. None without the file, as in a library."""
        try:
            found = json.loads(self.get(f"contents/pipeline.yaml?ref={quote(branch, safe='')}"))
        except Refused as reason:
            if "HTTP 404" in str(reason):
                return None
            raise
        try:
            if __package__:
                from tools.validate_pipeline import validate
            else:
                from validate_pipeline import validate
            aws = validate(base64.b64decode(found["content"]))["aws"]
        except Exception:  # never quote the configuration
            raise Refused("pipeline.yaml is invalid, so no release or pull request was created") from None
        return (aws["sandbox"] if "sandbox" in aws else aws["hom"]).get("enabled") is not False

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
        """The open pull requests of the branch."""
        owner = self.name.partition("/")[0]
        return json.loads(self.get(f"pulls?state=open&head={quote(owner + ':' + head, safe='')}"))

    def edit_pull(self, number, field, value):
        self.write_pull("-X", "PATCH", f"repos/{self.name}/pulls/{number}", "-f", f"{field}={value}")

    def redirect(self, head, pulls):
        """Point the pull request into main at the open release. GitHub accepts one per base, so the one of the flow gives way."""
        direct = next(pull for pull in pulls if pull["base"]["ref"] == "main")
        base = self.open_release(head)
        if not self.ahead(base, head):
            return f"{head} has nothing that {base} does not have, so pull request #{direct['number']} stays into main"
        done = f"Pull request #{direct['number']} of {head} now goes into {base} instead of main, which takes only a release"
        for other in pulls:
            if other["base"]["ref"] == base:
                if not (other["body"] or "").startswith(OPENED):
                    return f"{head} has pull request #{other['number']} into {base} and #{direct['number']} into main. Close one of them"
                self.edit_pull(other["number"], "state", "closed")
                done += f". Closed #{other['number']}, which the flow had opened for the same branch"
        self.edit_pull(direct["number"], "base", base)
        return done

    def open_pull(self, head, base, title, body, draft=False):
        try:
            made = json.loads(self.write_pull("-X", "POST", f"repos/{self.name}/pulls", "-f", f"title={title}", "-f", f"head={head}",
                                              "-f", f"base={base}", "-f", f"body={body}{READY if draft else ''}",
                                              *(("-F", "draft=true") if draft else ())))
        except Refused as reason:
            if draft and NO_DRAFTS in str(reason):  # a private repository on GitHub Free
                return self.open_pull(head, base, title, body) + ". It is not a draft, because the plan of this repository has none"
            raise Refused(f"{reason}{HINT if 'not accessible' in str(reason) else ''}") from None
        return f"Opened {'draft ' if draft else ''}pull request #{made['number']}, {head} into {base}"


def advance(event, repository):
    """The step that follows a push or a new pull request. Returns what was done."""
    pull = event.get("pull_request")
    if pull:
        if (pull["head"]["repo"] or {}).get("id") != pull["base"]["repo"]["id"]:
            return "A pull request of a fork stays as it is"
        head = pull["head"]["ref"]
    elif event.get("deleted") or not event["ref"].startswith("refs/heads/"):
        return "Nothing to do"
    else:
        head = event["ref"].removeprefix("refs/heads/")
    release, updates = BRANCH.fullmatch(head), DEPENDABOT.fullmatch(head)
    if updates and not pull:
        return "Dependabot opens its own pull request"
    if updates and pull["user"]["login"] != "dependabot[bot]":
        return f"{head} is a branch name of Dependabot, but another account opened the pull request, so it stays as it is"
    if not release and not updates and not CHANGE.fullmatch(head):
        return f"{head} is not feature/**, feat/**, dev/**, fix/**, chore/**, claude/** or release/X.Y.Z"
    try:
        if not repository.ahead("main", head):
            return f"{head} has nothing that main does not have"
    except Refused as reason:
        # An old run that is started again after the merge, which deleted the branch.
        if "HTTP 404" not in str(reason) or repository.exists(head):
            raise
        return f"{head} does not exist anymore, so there is nothing to open"
    pulls = repository.waiting(head)
    if pulls:
        if not release and any(found["base"]["ref"] == "main" for found in pulls):
            sandbox = repository.sandbox(head)
            # Dependabot always opens into main. In a library, which has no pipeline.yaml, main takes only a release.
            if sandbox or (updates and sandbox is None):
                return repository.redirect(head, pulls)
        return f"{head} already has pull request #{pulls[0]['number']} into {pulls[0]['base']['ref']}"
    if pull:
        return f"The pull request of {head} is not open anymore"
    if release:
        tag, latest = "v" + release[1], repository.latest()
        if latest and version(tag) <= latest:
            return f"{head} is not newer than the latest tag, so it has no pull request into main"
        return repository.open_pull(head, "main", f"release: {tag}", f"{OPENED} The merge creates the tag `{tag}`.",
                                    repository.draft_release)
    title = ((event.get("head_commit") or {}).get("message") or head).strip().splitlines()[0][:120]
    if repository.sandbox(head) is False:
        return repository.open_pull(head, "main", title, f"{OPENED} The sandbox is not active, so there is no release and no tag.")
    base = repository.open_release(head)
    if not repository.ahead(base, head):
        return f"{head} has nothing that {base} does not have"
    return repository.open_pull(head, base, title, f"{OPENED} After the merge, `{base}` gets a pull request into `main`.")


def main():
    repository = Repository(os.environ["GITHUB_REPOSITORY"], draft_release=os.environ.get("DRAFT_RELEASE") == "true")
    line = advance(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()), repository)
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(line + "\n")


if __name__ == "__main__":
    try:
        main()
    except Refused as reason:
        sys.exit(f"::error::{reason}")
