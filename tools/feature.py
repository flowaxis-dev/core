"""Read a consumer checkout and emit only the fields needed by Feature jobs."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from tools.validate_pipeline import MAX_BYTES, validate


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(root, branch):
    if not re.fullmatch(r"(?:feature|fix|dev)/.+|fix", branch):
        raise ValueError("unexpected source branch")
    config = root / "pipeline.yaml"
    if config.is_symlink() or not config.is_file() or config.stat().st_size > MAX_BYTES:
        raise ValueError("invalid pipeline file")
    data = validate(config.read_bytes())
    language = data["runtime"]["language"]
    if language == "go" and (data["runtime"]["version"] != "1.27.5" or data["infra"]["engine"] != "opentofu"
            or data["infra"]["version"] != "1.11.8"):
        raise ValueError("unsupported adapter version")
    for name in ("app", "infra"):
        folder = root / name
        if not folder.is_dir() or folder.is_symlink() or any(p.is_symlink() for p in folder.rglob("*")):
            raise ValueError("expected a clean source directory")
    for phase in ("build", "test"):
        work = data[phase].setdefault("working-directory", "app")
        entry = "go.mod" if language == "go" else "handler.py"
        if not (root / work / entry).is_file():
            raise ValueError("missing module")
    infra = data["infra"]["working-directory"]
    if not infra.isprintable() or not any((root / infra).glob("*.tf")):
        raise ValueError("missing infrastructure")
    kind = data["artifact"]["type"]
    if kind == "oci" and not (root / "app/Dockerfile").is_file():
        raise ValueError("missing Dockerfile")
    locks = {p.relative_to(root).as_posix(): digest(p)
             for name in ("app", "infra") for p in (root / name).rglob("*")
             if p.name in ("go.mod", "go.sum", ".terraform.lock.hcl") and p.is_file()}
    if language == "python":
        locks = {name: digest(root / name) for name in ("app/handler.py", "infra/main.tf")}
    return {"service": data["deployment"]["service"], "language": language, "engine": data["infra"]["engine"], "build": data["build"], "test": data["test"], "infra": infra,
            "kind": kind, "arch": data["build"].get("env", {}).get("GOARCH", "amd64"),
            "config": digest(config), "locks": locks}


if __name__ == "__main__":
    try:
        result = prepare(Path(sys.argv[1]), os.environ["SOURCE_BRANCH"])
    except Exception:
        sys.exit("invalid Feature source or unsupported configuration")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in result.items():
            print(key + "=" + (value if isinstance(value, str) else json.dumps(value)), file=out)
