"""Single-run Lambda simulation. Never write Git refs, PRs or cloud resources."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from identity_mock import Caller, Claims, MockOIDC
from lambda_mock import Binding, MockLambda, MockPublisher
from plan_mock import Context
from tools.delivery_mock import Delivery
from tools.validate_pipeline import validate
from tools.validate_zip import validate_zip

VERSION = r"(?:0|[1-9][0-9]*)"
RELEASE = re.compile(rf"release/({VERSION}\.{VERSION}\.{VERSION})")
ROLES = {op: "flowaxis-example-" + op for op in ("publish", "plan", "apply", "deploy")}


@dataclass(frozen=True)
class Merge:
    source: str
    target: str
    head: str
    revision: str
    tree: str
    locks: str
    executor: str
    merged: bool
    created: bool
    same_repository: bool
    checks: str

    def require_integrated(self):
        if (not self.merged or self.created or not self.same_repository or self.checks != "success"
                or not self.executor or not self.locks
                or not all(re.fullmatch("[0-9a-f]{40}", v) for v in (self.head, self.revision, self.tree))):
            raise ValueError("ineligible merge or unqualified revision")


@dataclass(frozen=True)
class Candidate:
    merge: Merge
    config: str
    issued: int
    expires: int
    artifact: str | None
    version: int | None


class Promotion:
    """One repository with independent synthetic account bindings and a shared state ledger."""
    def __init__(self, state):
        self.state = state
        self.services = {}
        self.pending = {}
        self.tags = {}
        self.attempted = set()
        self.serial = {}

    def _deliver(self, env, raw, event, path, digest, approve, now):
        account = {"hom": "111111111111", "prod": "222222222222"}[env]
        prefix = f"42/{env}"
        if env not in self.services:
            publisher = MockPublisher(Binding(account, "us-east-1", ROLES["publish"], "example", prefix))
            self.services[env] = MockLambda(publisher, f"example-api-{env}", ROLES["deploy"])
        service = self.services[env]
        attempt = f"{env}/{event.revision}"
        if attempt in self.attempted:
            raise ValueError("replayed delivery")
        self.attempted.add(attempt)
        caller = Caller("42", "refs/heads/" + event.target, env, event.executor, event.revision, attempt)
        ctx = Context("42", event.revision, attempt, env, account, "us-east-1", "api", prefix + "/api",
                      self.serial.get(env, "0"), sha256(raw).hexdigest(), event.locks, digest, event.executor)
        run = Delivery(raw, caller, ctx, MockOIDC(account, "us-east-1", ROLES), service, self.state)

        def session(stage):
            return Claims(caller, account, "us-east-1", ROLES[stage], stage,
                          attempt + "/" + stage, now, now + 30)

        receipt = run.publish(session("publish"), path, now)
        saved = run.plan(session("plan"), ["update" if env in self.serial else "create"], now)
        if approve(env, "apply", saved) is not True:
            raise ValueError("plan denied")
        self.state.approve(attempt, ctx, saved, now + 10)
        run.apply(session("apply"), attempt, saved, now)
        self.serial[env] = run.applied[0].state_version
        if approve(env, "deploy", receipt) is not True:
            raise ValueError("promotion denied")
        service.approve(attempt, receipt, now + 10)
        version = run.deploy(session("deploy"), now)
        service.readback(version, receipt)
        self.state.verify(*run.applied)
        return version

    def release(self, event, raw, build, approve, now):
        # Invalidate old evidence even if the replacement candidate fails its checks.
        previous = self.pending.pop(event.target, None)
        event.require_integrated()
        if (not RELEASE.fullmatch(event.target)
                or not re.fullmatch(r"(?:feature|dev|fix)/.+|fix", event.source)):
            raise ValueError("expected development to release")
        config = validate(raw)
        if (config["deployment"]["service"] != "lambda" or config["infra"]["engine"] != "opentofu"
                or config["runtime"]["version"] != "1.27.5" or config["infra"]["version"] != "1.11.8"):
            raise ValueError("unsupported promotion target")
        digest = version = None
        if config["aws"]["hom"]["enabled"]:
            path = build("hom")
            digest = validate_zip(path, config["build"].get("env", {}).get("GOARCH", "amd64"))
            version = self._deliver("hom", raw, event, path, digest, approve, now)
        candidate = Candidate(event, sha256(raw).hexdigest(), now, now + 60, digest, version)
        self.pending[event.target] = candidate
        return ("reuse" if previous else "create"), candidate

    def main(self, event, raw, build, approve, now, workspace):
        event.require_integrated()
        match = RELEASE.fullmatch(event.source)
        candidate = self.pending.get(event.source)
        if (not match or event.target != "main" or not candidate
                or not candidate.issued <= now < candidate.expires):
            raise ValueError("missing or expired release qualification")
        release = candidate.merge
        if (event.head != release.revision or event.tree != release.tree or event.locks != release.locks
                or event.executor != release.executor or sha256(raw).hexdigest() != candidate.config):
            raise ValueError("integrated content requires requalification")
        tag = "v" + match[1]
        if tag in self.tags:
            raise ValueError("immutable tag already exists")
        if f"prod/{event.revision}" in self.attempted:
            raise ValueError("replayed delivery")
        config = validate(raw)
        if config["aws"]["hom"]["enabled"]:
            hom = self.services["hom"]
            receipt = hom.versions[candidate.version]
            hom.readback(candidate.version, receipt)
            hom.publisher.verify(receipt, candidate.artifact)
            path = Path(workspace) / f"{event.revision}.zip"
            with path.open("xb") as out:
                out.write(hom.publisher.objects[receipt.key, receipt.version])
            digest = candidate.artifact
        else:
            path = build("prod")
            digest = validate_zip(path, config["build"].get("env", {}).get("GOARCH", "amd64"))
        self._deliver("prod", raw, event, path, digest, approve, now)
        self.tags[tag] = event.revision
        del self.pending[event.source]
        return tag
