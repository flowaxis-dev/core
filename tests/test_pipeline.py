import copy
import importlib.util
from pathlib import Path
import unittest
import yaml
from jsonschema import ValidationError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("validator", ROOT / "tools/validate_pipeline.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

class ContractTests(unittest.TestCase):
    def setUp(self):
        self.raw = (ROOT / "examples/aws-lambda/pipeline.yaml").read_bytes()
        self.data = yaml.safe_load(self.raw)

    def check(self):
        return v.validate(yaml.safe_dump(self.data).encode())

    def test_lambda(self): self.check()
    def test_ecs(self): v.validate((ROOT / "examples/aws-ecs/pipeline.yaml").read_bytes())
    def test_ec2(self):
        self.data["deployment"]["service"] = "ec2"
        self.data["artifact"]["type"] = "oci"
        del self.data["aws"]["prod"]["lambda"]
        self.data["aws"]["prod"]["ec2"] = {"deployment-group": "example"}
        self.check()
    def test_hom_enabled(self):
        self.data["aws"]["hom"] = {"enabled": True, **copy.deepcopy(self.data["aws"]["prod"])}
        self.check()
    def test_hom_disabled_with_account(self):
        self.data["aws"]["hom"]["account"] = "111111111111"
        with self.assertRaises(ValidationError): self.check()
    def test_hom_disabled_with_full_target(self):
        self.data["aws"]["hom"] = {"enabled": False, **copy.deepcopy(self.data["aws"]["prod"])}
        self.assertIs(self.check()["aws"]["hom"]["enabled"], False)
        del self.data["aws"]["hom"]["lambda"]
        with self.assertRaises(ValidationError): self.check()
    def test_hom_disabled_with_another_service(self):
        self.data["aws"]["hom"] = {"enabled": False, **copy.deepcopy(self.data["aws"]["prod"]),
                                   "ec2": {"deployment-group": "example"}}
        with self.assertRaises(ValidationError): self.check()
    def test_hom_enabled_missing_target(self):
        self.data["aws"]["hom"] = {"enabled": True, "account": "111111111111", "region": "us-east-1"}
        with self.assertRaises(ValidationError): self.check()
    def test_missing_prod(self):
        del self.data["aws"]["prod"]
        with self.assertRaises(ValidationError): self.check()
    def test_no_hom_default(self):
        del self.data["aws"]["hom"]
        with self.assertRaises(ValidationError): self.check()
    def test_wrong_artifact(self):
        self.data["artifact"]["type"] = "oci"
        with self.assertRaises(ValidationError): self.check()
    def test_wrong_service_target(self):
        self.data["aws"]["prod"]["ecs"] = {"cluster":"example","service":"example","container":"app"}
        with self.assertRaises(ValidationError): self.check()
    def test_unknown_runtime(self):
        self.data["runtime"]["language"] = "python"
        with self.assertRaises(ValidationError): self.check()
    def test_path_traversal(self):
        self.data["infra"]["working-directory"] = "infra/../outside"
        with self.assertRaises(ValidationError): self.check()
    def test_dockerfile_override(self):
        self.data["artifact"]["dockerfile"] = "other/Dockerfile"
        with self.assertRaises(ValidationError): self.check()
    def test_orchestration_override(self):
        self.data["pipeline"] = {"skip_tests": True}
        with self.assertRaises(ValidationError): self.check()
    def test_account_is_string(self):
        self.data["aws"]["prod"]["account"] = 222222222222
        with self.assertRaises(ValidationError): self.check()
    def test_duplicate_keys(self):
        with self.assertRaises(ValueError): v.validate(self.raw + b"\nschema: v1\n")
    def test_aliases(self):
        with self.assertRaises(ValueError): v.validate(b"a: &a [1]\nb: *a\n")
    def test_unknown_yaml_tag(self):
        with self.assertRaises(yaml.YAMLError): v.validate(b"!unknown value")
    def test_size(self):
        with self.assertRaises(ValueError): v.validate(b" " * (v.MAX_BYTES + 1))


    def test_scripts(self):
        for phase in ("build", "test"):
            del self.data[phase]["parameters"]
            self.data[phase]["script"] = "echo ready\ngo version"
            self.data[phase]["working-directory"] = "app/api"
        self.check()

    def test_restricted_options(self):
        for phase, key, value in [
            ("build", "flags", []), ("build", "parameters", ["-o"]),
            ("build", "output", "wrong"), ("build", "env", {"PATH": "."}),
            ("test", "env", {"GOARCH": "arm64"}), ("test", "report", "text"),
            ("test", "parameters", ["-run=none"]), ("test", "parameters", ["-coverprofile=x"]),
            ("test", "script", "true"), ("build", "script", "false"),
            ("build", "working-directory", "app/../infra"),
        ]:
            with self.subTest(key=key, value=value):
                self.data = yaml.safe_load(self.raw)
                self.data[phase][key] = value
                with self.assertRaises(ValidationError): self.check()

    def test_roles(self):
        roles = self.data["aws"]["prod"]["roles"]
        roles["apply"] = roles["plan"]
        with self.assertRaises(ValueError): self.check()
        del roles["apply"]
        with self.assertRaises(ValidationError): self.check()

    def test_ambiguous_yaml(self):
        with self.assertRaises(ValueError): v.validate(self.raw.replace(b"false", b"off"))
        with self.assertRaises(yaml.YAMLError): v.validate(self.raw.replace(b"false", b"!!bool false"))


class ContractV2Tests(unittest.TestCase):
    def setUp(self):
        self.raw = (ROOT / "examples/delivery/pipeline.yaml").read_bytes()
        self.data = yaml.safe_load(self.raw)

    def check(self):
        return v.validate(yaml.safe_dump(self.data).encode())

    def test_example(self):
        self.assertEqual(set(self.check()["aws"]), {"prefix", "sandbox", "prod"})

    def test_destroy_is_an_optional_boolean(self):
        del self.data["infra"]["destroy"]
        self.check()
        self.data["infra"]["destroy"] = "true"
        with self.assertRaises(ValidationError): self.check()

    def test_only_prod(self):
        self.data["aws"]["sandbox"] = {"enabled": False}
        self.check()

    def test_removed_keys(self):
        for change in ({"hom": {"enabled": False}}, {"roles": {}}):
            with self.subTest(change), self.assertRaises(ValidationError):
                self.data = yaml.safe_load(self.raw)
                self.data["aws"].update(change)
                self.check()
        self.data = yaml.safe_load(self.raw)
        self.data["aws"]["prod"]["roles"] = {"plan": "other"}
        with self.assertRaises(ValidationError): self.check()

    def test_required_keys(self):
        for key in ("prefix", "sandbox", "prod"):
            with self.subTest(key), self.assertRaises(ValidationError):
                self.data = yaml.safe_load(self.raw)
                del self.data["aws"][key]
                self.check()

    def test_separate_accounts(self):
        self.data["aws"]["sandbox"]["account"] = self.data["aws"]["prod"]["account"]
        with self.assertRaisesRegex(ValueError, "separate accounts"): self.check()

    def test_unknown_versions(self):
        for version in ("v3", 2, None, ["v2"]):
            with self.subTest(version), self.assertRaises(ValidationError):
                self.data["schema"] = version
                self.check()


class StaticSiteTests(ContractV2Tests):
    def setUp(self):
        self.raw = (ROOT / "examples/delivery/site-pipeline.yaml").read_bytes()
        self.data = yaml.safe_load(self.raw)

    def test_a_site_has_its_own_block(self):
        for name in ("sandbox", "prod"):
            for change in ({"lambda": {"function-name": "x"}}, {"static-site": {}}, {"static-site": {"name": "Web"}}, {"static-site": {"name": "a" * 31}}):
                with self.subTest(name=name, change=change), self.assertRaises(ValidationError):
                    self.data = yaml.safe_load(self.raw)
                    self.data["aws"][name].update(change)
                    self.check()
            with self.assertRaises(ValidationError):
                self.data = yaml.safe_load(self.raw)
                del self.data["aws"][name]["static-site"]
                self.check()

    def test_build_variables_are_a_closed_list_of_public_names(self):
        for name in ("sandbox", "prod"):
            for good in ({}, {"PUBLIC_SITE_URL": "https://www.example.com/?a=b"}, {"PUBLIC_A": "é", "PUBLIC_B_2": "x" * 1024}):
                self.data = yaml.safe_load(self.raw)
                self.data["aws"][name]["static-site"]["build-env"] = good
                with self.subTest(name=name, good=list(good)):
                    self.assertEqual(self.check()["aws"][name]["static-site"]["build-env"], good)
            for bad in ({"SITE_URL": "x"}, {"NODE_OPTIONS": "x"}, {"PUBLIC_": "x"}, {"PUBLIC_a": "x"}, {"XPUBLIC_A": "x"}, {"PUBLIC_A\n": "x"}, {"PUBLIC_A": 1},
                        {"PUBLIC_A": True}, {"PUBLIC_A": ""}, {"PUBLIC_A": "a\nb"}, {"PUBLIC_A": "a\n"}, {"PUBLIC_A": "a\u2028b"}, {"PUBLIC_A": "x" * 1025},
                        {f"PUBLIC_{index}": "x" for index in range(21)}, ["PUBLIC_A=x"], None):
                self.data["aws"][name]["static-site"]["build-env"] = bad
                with self.subTest(name=name, bad=str(bad)[:40]), self.assertRaises((ValidationError, ValueError)):
                    self.check()

    def test_node_builds_sites_only(self):
        for path, value in ((("deployment", "service"), "lambda"), (("deployment", "service"), "ecs"), (("runtime", "language"), "go"),
                            (("runtime", "version"), "22.0.0"), (("artifact", "type"), "oci"), (("test", "coverage"), True),
                            (("test", "script"), "npm test"), (("build", "script"), "npm run build"), (("build", "env"), {}),
                            (("build", "output"), "../dist"), (("build", "output"), "/dist"), (("build", "output"), "dist/../..")):
            with self.subTest(path=path, value=value), self.assertRaises(ValidationError):
                self.data = yaml.safe_load(self.raw)
                self.data[path[0]][path[1]] = value
                self.check()
        self.data = yaml.safe_load(self.raw)
        del self.data["build"]["output"]
        with self.assertRaises(ValidationError): self.check()

    def test_a_function_has_no_output_directory(self):
        data = yaml.safe_load((ROOT / "examples/delivery/pipeline.yaml").read_bytes())
        data["deployment"]["service"], data["artifact"]["type"] = "ecs", "oci"
        for name in ("sandbox", "prod"):
            del data["aws"][name]["lambda"]
            data["aws"][name]["ecs"] = {"cluster": "c", "service": "s", "container": "c"}
        self.data = data
        self.check()
        data["build"]["output"] = "dist/web"
        with self.assertRaises(ValidationError): self.check()


if __name__ == "__main__": unittest.main()
