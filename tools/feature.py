"""Read a consumer checkout and emit only the fields needed by Feature jobs."""
import hashlib
import json
import os
from pathlib import Path
import sys

from tools.gate import DEVELOPMENT
from tools.provenance import MATRIX


ENTRIES = {"go": ("go.mod",), "node": ("package.json", "package-lock.json"), "python": ("handler.py",)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validated(config, cache=None):
    """Parse pipeline.yaml, reusing a result the workflow restored for these exact bytes."""
    raw = config.read_bytes()
    seen = hashlib.sha256(raw).hexdigest()
    if cache is not None and cache.is_file() and not cache.is_symlink():
        try:
            entry = json.loads(cache.read_bytes())
            if entry["config"] == seen:
                return entry["data"]
        except (ValueError, KeyError, TypeError):
            pass
    # Imported here so a cache hit needs no third-party packages.
    from tools.validate_pipeline import validate
    data = validate(raw)
    if cache is not None:
        cache.write_text(json.dumps({"config": seen, "data": data}), encoding="utf-8")
    return data


def supported_profile(config):
    language, engine = config["runtime"]["language"], config["infra"]["engine"]
    return (any(p["language"] == language and p["engine"] == engine for p in MATRIX["profiles"])
            and config["runtime"]["version"] == MATRIX["tools"][language]
            and config["infra"]["version"] == MATRIX["tools"][engine])


def prepare(root, branch, cache=None, base=""):
    if not DEVELOPMENT.fullmatch(branch):
        raise ValueError("unexpected source branch")
    config = root / "pipeline.yaml"
    if config.is_symlink() or not config.is_file() or config.stat().st_size > 65536:
        raise ValueError("invalid pipeline file")
    data = validated(config, cache)
    aws = data["aws"]
    sandbox = (aws["sandbox"] if "sandbox" in aws else aws["hom"]).get("enabled") is not False
    if base == "main" and sandbox:
        raise ValueError("an active sandbox goes through a release")
    # A site is built as in the environment that it reaches next.
    target = aws["sandbox"] if "sandbox" in aws and sandbox else aws["prod"]
    build_env = target.get("static-site", {}).get("build-env", {})
    language = data["runtime"]["language"]
    if not supported_profile(data):
        raise ValueError("unsupported adapter version")
    for name in ("app", "infra"):
        folder = root / name
        if not folder.is_dir() or folder.is_symlink() or any(p.is_symlink() for p in folder.rglob("*")):
            raise ValueError("expected a clean source directory")
    for phase in ("build", "test"):
        work = data[phase].setdefault("working-directory", "app")
        if not all((root / work / entry).is_file() for entry in ENTRIES[language]):
            raise ValueError("missing module")
    infra = data["infra"]["working-directory"]
    if not infra.isprintable() or not any((root / infra).glob("*.tf")):
        raise ValueError("missing infrastructure")
    kind = data["artifact"]["type"]
    if kind == "oci" and not (root / "app/Dockerfile").is_file():
        raise ValueError("missing Dockerfile")
    locks = {p.relative_to(root).as_posix(): digest(p)
             for name in ("app", "infra") for p in (root / name).rglob("*")
             if p.name in ("go.mod", "go.sum", "package.json", "package-lock.json", ".terraform.lock.hcl") and p.is_file()}
    if language == "python":
        locks = {name: digest(root / name) for name in ("app/handler.py", "infra/main.tf")}
    return {"service": data["deployment"]["service"], "language": language, "engine": data["infra"]["engine"], "build": data["build"], "test": data["test"], "infra": infra,
            "kind": kind, "arch": data["build"].get("env", {}).get("GOARCH", "amd64"),
            "config": digest(config), "locks": locks, "sandbox": sandbox, "build-env": build_env}


if __name__ == "__main__":
    try:
        cache = os.environ.get("CONTRACT_CACHE")
        result = prepare(Path(sys.argv[1]), os.environ["SOURCE_BRANCH"], Path(cache) if cache else None,
                         os.environ.get("GITHUB_BASE_REF", ""))
        # A restored entry is data from storage: it must not add output lines.
        if any(c in value for value in result.values() if isinstance(value, str) for c in "\r\n"):
            raise ValueError("multiline output")
    except Exception:
        sys.exit("invalid Feature source or unsupported configuration")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in result.items():
            print(key + "=" + (value if isinstance(value, str) else json.dumps(value)), file=out)
