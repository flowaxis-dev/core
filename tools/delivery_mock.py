"""Offline orchestration. All authority and observations are supplied by test fixtures."""
from dataclasses import replace
from hashlib import sha256

from tools.validate_zip import validate_package
from tools.validate_pipeline import validate


def supported_profile(config):
    return (config["runtime"]["language"], config["runtime"]["version"],
            config["infra"]["engine"], config["infra"]["version"]) in {
        ("go", "1.27.5", "opentofu", "1.11.8"),
        ("python", "3.12", "terraform", "1.13.5"),
    }


class Delivery:
    def __init__(self, raw, caller, context, oidc, service, state):
        if sha256(raw).hexdigest() != context.config_digest:
            raise ValueError("configuration drift")
        config = validate(raw)
        env = caller.environment
        if env not in ("prod", "hom"):
            raise ValueError("unknown environment")
        target = config["aws"][env]
        binding = service.publisher.trusted
        if (config["deployment"] != {"provider": "aws", "service": "lambda"}
                or config["artifact"]["type"] != "zip" or not supported_profile(config)
                or (env == "hom" and target.get("enabled") is not True)
                or (env == "prod" and caller.ref != "refs/heads/main")
                or (env == "hom" and not caller.ref.startswith("refs/heads/release/"))):
            raise ValueError("ineligible target")
        if (caller.repository_id != context.repository_id or caller.revision != context.revision
                or caller.run_attempt != context.run_attempt or env != context.environment
                or not target["account"] == binding.account == context.account == oidc.account
                or not target["region"] == binding.region == context.region == oidc.region
                or target["roles"] != oidc.roles or target["roles"]["publish"] != binding.role
                or service.identity != (binding.account, oidc.roles["deploy"])
                or target["lambda"]["function-name"] != service.function):
            raise ValueError("destination or run does not match independent bindings")
        self.config = config
        self.caller = caller
        self.context = context
        self.oidc = oidc
        self.service = service
        self.state = state
        self.receipt = None
        self.applied = None

    def publish(self, claims, path, now):
        identity = self.oidc.assume(claims, self.caller, "publish", now)
        if validate_package(path, self.config) != self.context.artifact_digest:
            raise ValueError("unqualified ZIP")
        payload = path.read_bytes()
        if sha256(payload).hexdigest() != self.context.artifact_digest:
            raise ValueError("ZIP changed after inspection")
        publisher = self.service.publisher
        self.receipt = publisher.publish(publisher.trusted, identity, payload)
        return self.receipt

    def _verify(self):
        if self.receipt is None:
            raise ValueError("publication required")
        self.service.publisher.verify(self.receipt, self.context.artifact_digest)

    def plan(self, claims, actions, now):
        self.oidc.assume(claims, self.caller, "plan", now)
        self._verify()
        return self.state.plan(self.context, actions)

    def apply(self, claims, ticket, saved, now):
        self.oidc.assume(claims, self.caller, "apply", now)
        self._verify()
        serial = self.state.apply(ticket, self.context, saved, now)
        self.applied = replace(self.context, state_version=serial), saved
        self.state.verify(*self.applied)

    def deploy(self, claims, now):
        identity = self.oidc.assume(claims, self.caller, "deploy", now)
        if self.applied is None:
            raise ValueError("approved apply required")
        self._verify()
        self.state.verify(*self.applied)
        return self.service.promote(self.caller.run_attempt, identity, self.receipt, now)

    def rollback(self, claims, ticket, previous, now):
        identity = self.oidc.assume(claims, self.caller, "deploy", now)
        if self.applied is None:
            raise ValueError("missing applied context")
        self.state.verify(*self.applied)
        return self.service.promote(ticket, identity, previous, now, rollback=True)
