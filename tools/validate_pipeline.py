"""Offline validation. Never execute values or print configuration contents."""
import argparse
import json
from pathlib import Path
import sys
import yaml
from jsonschema import Draft202012Validator

MAX_BYTES = 65536
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
# v1 stays readable for the simulations and for consumers that have not moved yet.
SCHEMAS = {name: CONTRACTS / f"pipeline-{name}.schema.json" for name in ("v1", "v2")}

class UniqueSafeLoader(yaml.SafeLoader):
    def construct_scalar(self, node):
        value = super().construct_scalar(node)
        if any(ord(c) < 32 and c not in "\n\t" for c in value):
            raise ValueError("control character")
        if node.tag.endswith(":bool") and value not in ("true", "false"):
            raise ValueError("ambiguous boolean")
        return value

def unique_mapping(loader, node):
    out = {}
    for k, v in node.value:
        key = loader.construct_object(k, deep=True)
        if not isinstance(key, str) or key in out:
            raise ValueError("non-string or duplicate YAML key")
        out[key] = loader.construct_object(v, deep=True)
    return out

UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)

def validate(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("configuration too large")
    # Reject aliases/anchors to avoid expansion and implicit merge semantics.
    for token in yaml.scan(raw):
        if isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken)):
            raise ValueError("YAML anchors and aliases are unsupported")
        if isinstance(token, yaml.tokens.TagToken):
            raise yaml.YAMLError("explicit tags are unsupported")
    data = yaml.load(raw, Loader=UniqueSafeLoader)
    # An unknown version is judged, and refused, by the newest contract.
    version = data.get("schema") if isinstance(data, dict) else None
    path = SCHEMAS.get(version) if isinstance(version, str) else None
    schema = json.loads((path or SCHEMAS["v2"]).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(data)
    for stage in ("build", "test"):
        for key, value in data[stage].items():
            if isinstance(value, str) and key != "script" and not value.isprintable():
                raise ValueError("invalid stage value")
    if data["schema"] == "v2":
        sandbox, prod = data["aws"]["sandbox"], data["aws"]["prod"]
        if sandbox.get("account") == prod["account"]:
            raise ValueError("sandbox and prod need separate accounts")
        for target in (sandbox, prod):
            for item in target.get("static-site", {}).get("build-env", {}).items():
                if not "".join(item).isprintable():
                    raise ValueError("invalid build variable")
        return data
    for target in data["aws"].values():
        if "roles" in target and len(set(target["roles"].values())) != 4:
            raise ValueError("each operation requires a separate role")
    return data

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    try:
        with args.config.open("rb") as source:
            validate(source.read(MAX_BYTES + 1))
    except Exception:
        print("PIPELINE_CONFIG=INVALID", file=sys.stderr)
        return 1
    print("PIPELINE_CONFIG=VALID")
    return 0

if __name__ == "__main__":
    sys.exit(main())
