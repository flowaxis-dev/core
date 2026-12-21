"""Evaluate a candidate major alias without creating or updating Git refs."""
import re


def check_alias(release, sha, refs, *, qualified, protected, approved):
    match = re.fullmatch(r"v1\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", release)
    if not match or not re.fullmatch("[0-9a-f]{40}", sha) or refs.get(release) != sha:
        raise ValueError("missing immutable v1 release")
    if not (qualified is True and protected is True and approved is True):
        raise ValueError("release evidence, protection and authorization required")
    if "v1" in refs and refs["v1"] != sha:
        previous = [tuple(map(int, tag[1:].split("."))) for tag, value in refs.items()
                    if value == refs["v1"] and re.fullmatch(r"v1\.\d+\.\d+", tag)]
        if not previous or max(previous) >= tuple(map(int, release[1:].split("."))):
            raise ValueError("unknown current version or downgrade")
    return "unchanged" if refs.get("v1") == sha else "eligible"
