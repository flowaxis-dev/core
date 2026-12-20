"""Validate the original Go Lambda ZIP received from the Feature runner."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from tools.feature import prepare
from tools.provenance import MATRIX, fingerprint
from tools.validate_zip import validate_zip

ROOT = Path("examples/aws-lambda")


def verify_feature(source, digest, env):
    record = json.loads(env["FEATURE_RECORD"])
    expected = dict(profile=ROOT.as_posix(), kind="zip", subject="zip", arch=source["arch"],
                    sha256=digest, config=source["config"], locks=fingerprint(source["locks"]),
                    matrix=fingerprint(MATRIX), revision=env["GITHUB_SHA"], core=env["GITHUB_WORKFLOW_SHA"],
                    run=int(env["GITHUB_RUN_ID"]), attempt=int(env["GITHUB_RUN_ATTEMPT"]),
                    repository_id=int(env["GITHUB_REPOSITORY_ID"]), event="pull_request",
                    head=env["PR_HEAD"], caller=env["GITHUB_WORKFLOW_SHA"],
                    tree=subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip())
    if any(record.get(key) != value for key, value in expected.items()):
        raise ValueError("Feature evidence differs from the received ZIP")


def build(adapters, out, *, env=None):
    source = prepare(ROOT, "feature/example")
    if ((source["language"], source["engine"], source["service"], source["kind"])
            != ("go", "opentofu", "lambda", "zip")
            or any("script" in source[key] for key in ("build", "test"))):
        raise ValueError("expected the declarative Go Lambda fixture")

    def phase(stage, options, filename):
        subprocess.run([sys.executable, "-B", adapters / "runtime-go/tools/package_go.py",
                        ROOT / options["working-directory"], out / filename, "--stage", stage],
                       env=dict(os.environ, PHASE_JSON=json.dumps(options)), check=True)

    declared = out / "declared.zip"
    if env is None or env["GITHUB_BASE_REF"] == "main":
        # Standalone regression only. Release PRs must never rebuild a missing ZIP.
        phase("test", source["test"], "report.jsonl")
        phase("build", source["build"], declared.name)
        digest = validate_zip(declared, source["arch"])
    else:
        inbox = out / "feature-zip"
        received, = inbox.iterdir()
        if inbox.is_symlink() or received.is_symlink() or not received.is_file():
            raise ValueError("expected one regular Feature ZIP")
        digest = validate_zip(received, source["arch"])
        verify_feature(source, digest, env)
        with received.open("rb") as src, declared.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        print("Verified original Feature ZIP", digest)
    subprocess.run([sys.executable, "-B", adapters / "iac-opentofu/tools/validate.py",
                    ROOT / source["infra"]], check=True)
    if prepare(ROOT, "feature/example") != source:
        raise ValueError("source inputs changed")
    # A different build exists only to exercise the rollback scenario.
    phase("build", dict(source["build"], parameters=["-trimpath"]), "alternate.zip")
    if validate_zip(out / "alternate.zip", source["arch"]) == digest:
        raise ValueError("expected distinct rollback fixture")
    return digest


if __name__ == "__main__":
    digest = build(Path("adapters"), Path(os.environ["RUNNER_TEMP"]), env=os.environ)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("digest=" + digest, file=output)
