"""Read one AWS target from pipeline.yaml. The file selects a target; it never authorizes access."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

if __package__:
    from tools.validate_pipeline import MAX_BYTES, validate
else:
    from validate_pipeline import MAX_BYTES, validate

INFRA = ("terraform-plan", "terraform")
# The deployment services that deliver, with their actions. The first one publishes a new ZIP.
SERVICES = {"lambda": ("lambda-deploy", *INFRA), "static-site": ("site-deploy", "site-rollback", *INFRA)}
ACTIONS = tuple(dict.fromkeys(action for actions in SERVICES.values() for action in actions))


class Refused(ValueError):
    """A message that is safe to print: it never quotes the configuration."""


def environment(ref):
    """The branch decides the environment. Nobody chooses it when a run starts."""
    if ref in ("refs/heads/main", "refs/heads/tmp/target-action-proof"):
        return "prod"
    if re.fullmatch(r"refs/heads/release/[A-Za-z0-9._/-]+", ref):
        return "sandbox"
    raise Refused("only main (prod) and release/** (sandbox) deliver")


def resolve(raw, ref, action):
    """Return the workflow outputs. A disabled sandbox returns enabled=false and no target."""
    if action not in ACTIONS:
        raise Refused("unknown action, use " + ", ".join(ACTIONS))
    name = environment(ref)
    data = validate(raw)
    if data["schema"] != "v2":
        raise Refused("this version needs schema v2, see docs/pipeline-v2.md")
    service = data["deployment"]["service"]
    if service not in SERVICES or data["infra"]["engine"] != "opentofu":
        raise Refused("only Lambda and static-site targets with OpenTofu are supported")
    if action not in SERVICES[service]:
        raise Refused(f"{action} is not an action of {service}, use " + ", ".join(SERVICES[service]))
    target = data["aws"][name]
    if target.get("enabled") is False:
        return {"enabled": "false", "environment": name}
    destroy = data["infra"].get("destroy", False)
    publish, rollback = action == SERVICES[service][0], action == "site-rollback"
    if destroy and (publish or rollback):
        raise Refused("infra.destroy is true, so nothing was published. Set it to false to deploy, "
                      "or run the terraform action to destroy")
    prefix, account, region = data["aws"]["prefix"], target["account"], target["region"]
    return {"enabled": "true", "environment": name, "account": account, "region": region,
            "service": service,
            "app": target["lambda"]["function-name"] if service == "lambda" else target["static-site"]["name"], "project": data["project"]["name"], "prefix": prefix,
            "app-directory": data["build"]["working-directory"], "output-directory": data["build"].get("output", ""), "infra-directory": data["infra"]["working-directory"],
            "build-env": json.dumps(target.get("static-site", {}).get("build-env", {}), sort_keys=True),
            "destroy": str(destroy).lower(), "publish": str(publish).lower(), "rollback": str(rollback).lower(),
            "operation": "plan" if action == "terraform-plan" else "destroy" if destroy else "apply"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("action")
    args = parser.parse_args()
    with args.config.open("rb") as source:
        outputs = resolve(source.read(MAX_BYTES + 1), os.environ["GITHUB_REF"], args.action)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in outputs.items())
    print(f"TARGET={'ENABLED' if outputs['enabled'] == 'true' else 'DISABLED'}")


if __name__ == "__main__":
    try:
        main()
    except Refused as reason:
        print(f"::error::{reason}")
        sys.exit("TARGET=REFUSED")
    except Exception:
        sys.exit("TARGET=INVALID")
