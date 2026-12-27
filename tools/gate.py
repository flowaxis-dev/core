"""Read-only promotion preview. Never write a PR or accept an arbitrary target."""
import json
import os
import re
import subprocess


VERSION = r"(?:0|[1-9][0-9]*)"
RELEASE = re.compile(rf"release/({VERSION}\.{VERSION}\.{VERSION})")
# The same branches that tools/release_flow.py opens pull requests for, and the ones of Dependabot.
DEVELOPMENT = re.compile(r"(?:feature|feat|dev|fix|chore|claude|dependabot)/.+|fix")


def preview(branches, pulls, head, requested=""):
    eligible = [b for b in branches if RELEASE.fullmatch(b)]
    if not requested and len(eligible) == 1:
        requested = eligible[0]
    # tools/feature.py accepts main only while the sandbox is off.
    if requested != "main" and requested not in eligible:
        raise ValueError("select one existing release branch")
    existing = any(p["head"] == head and p["base"] == requested for p in pulls)
    return {"target": requested, "preview": "reuse" if existing else "create"}


def check(kind, results):
    expected = {"source": "success", "build": "success", "test": "success",
                "docker": "success" if kind == "oci" else "skipped"}
    if kind not in ("oci", "zip") or results != expected:
        raise ValueError("invalid Feature results")


def read(path, query):
    raw = subprocess.check_output(["gh", "api", "--paginate", "repos/" + os.environ["GITHUB_REPOSITORY"]
                                   + path, "--jq", query], timeout=45, text=True)
    return raw.splitlines()


if __name__ == "__main__":
    repo = os.environ["GITHUB_REPOSITORY"]
    branches = read("/branches?per_page=100", ".[].name")
    pulls = read("/pulls?state=open&per_page=100", ".[] | {repo:.head.repo.full_name,head:.head.ref,base:.base.ref} | @json")
    matches = [p for p in map(json.loads, pulls) if p["repo"] == repo]
    print(json.dumps(preview(branches, matches, os.environ["SOURCE_BRANCH"], os.environ["TARGET"])))
