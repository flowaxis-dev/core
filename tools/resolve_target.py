"""Read one AWS target from pipeline.yaml. The file selects a target; it never authorizes access."""
import argparse
import os
from pathlib import Path
import sys

if __package__:
    from tools.validate_pipeline import MAX_BYTES, validate
else:
    from validate_pipeline import MAX_BYTES, validate


def resolve(raw, environment):
    """Return the workflow outputs. A disabled target returns enabled=false and nothing else."""
    data = validate(raw)
    if data["deployment"]["service"] != "lambda":
        raise ValueError("only Lambda targets are supported")
    if environment not in ("prod", "hom"):
        raise ValueError("unknown environment")
    target = data["aws"][environment]
    if environment == "hom" and target["enabled"] is not True:
        return {"enabled": "false"}
    other = data["aws"]["prod" if environment == "hom" else "hom"]
    if other.get("account") == target["account"]:
        raise ValueError("prod and hom need separate accounts")
    return {"enabled": "true", "account": target["account"], "region": target["region"],
            "app": target["lambda"]["function-name"],
            **{f"{name}-role": target["roles"][name] for name in ("publish", "plan", "apply")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("environment")
    args = parser.parse_args()
    with args.config.open("rb") as source:
        outputs = resolve(source.read(MAX_BYTES + 1), args.environment)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in outputs.items())
    print(f"TARGET={'ENABLED' if outputs['enabled'] == 'true' else 'DISABLED'}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("TARGET=INVALID")
