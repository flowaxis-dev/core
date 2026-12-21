"""Run with both pinned adapters on PYTHONPATH and two ephemeral Lambda packages."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
import yaml

from identity_mock import Caller, Claims, MockOIDC
from lambda_mock import Binding, MockLambda, MockPublisher
from plan_mock import Context, MockState
from tools.delivery_mock import Delivery
from tools.feature import prepare
from tools.provenance import fingerprint
from tools.promotion_mock import Merge, Promotion

ROOT = Path(__file__).resolve().parents[1] / "examples/aws-lambda"
RAW = (ROOT / "pipeline.yaml").read_bytes()
ROLES = {stage: "flowaxis-example-" + stage for stage in ("publish", "plan", "apply", "deploy")}
ACCOUNT = "222222222222"
REGION = "us-east-1"


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = MockState(Path(tmp.name) / "synthetic.db")
        self.addCleanup(self.state.close)
        self.oidc = MockOIDC(ACCOUNT, REGION, ROLES)
        self.publisher = MockPublisher(Binding(ACCOUNT, REGION, ROLES["publish"], "example", "42/prod"))
        self.service = MockLambda(self.publisher, "example-api-prod", ROLES["deploy"])
        self.nonce = 0

    def run_for(self, number):
        path = Path(os.environ[f"PACKAGE_{number}"])
        caller = Caller("42", "refs/heads/main", "prod", "core@fixture", f"commit-{number}", f"{number}/1")
        context = Context("42", caller.revision, caller.run_attempt, "prod", ACCOUNT, REGION,
                          "api", "42/prod/api", str(number - 1), sha256(RAW).hexdigest(),
                          fingerprint(prepare(ROOT, "feature/example")["locks"]),
                          sha256(path.read_bytes()).hexdigest(), "tofu-1.11.8/mock")
        return Delivery(RAW, caller, context, self.oidc, self.service, self.state), path

    def claims(self, run, stage):
        self.nonce += 1
        return Claims(run.caller, ACCOUNT, REGION, ROLES[stage], stage, str(self.nonce), 1, 100)

    def delivered(self, number):
        run, path = self.run_for(number)
        receipt = run.publish(self.claims(run, "publish"), path, 2)
        saved = run.plan(self.claims(run, "plan"), ["create" if number == 1 else "update"], 3)
        ticket = "plan-" + str(number)
        self.state.approve(ticket, run.context, saved, 20)
        run.apply(self.claims(run, "apply"), ticket, saved, 4)
        self.service.approve(run.caller.run_attempt, receipt, 20)
        self.assertEqual(run.deploy(self.claims(run, "deploy"), 5), number)
        return run

    def test_go_original_without_rebuild(self):
        self.promote(ROOT, Path(os.environ["PACKAGE_1"]))

    def test_python_original_without_rebuild(self):
        self.promote(ROOT.parent / "aws-python", Path(os.environ["PYTHON_ZIP"]))

    def promote(self, root, path):
        raw = (root / "pipeline.yaml").read_bytes()
        locks = fingerprint(prepare(root, "feature/example")["locks"])
        original = path.read_bytes()
        requests = []
        flow = Promotion(self.state)
        event = Merge("feature/example", "release/1.0.0", "a"*40, "b"*40, "c"*40,
                      locks, "core@fixture", True, False, True, "success")
        main = replace(event, source=event.target, target="main", head=event.revision, revision="d"*40)

        def receive(env):
            requests.append(env)
            return path

        def approve(env, stage, evidence):
            return env == "prod" and stage in ("apply", "deploy")

        flow.release(event, raw, receive, approve, 1)
        self.assertFalse(flow.services)
        self.assertEqual(flow.main(main, raw, receive, approve, 2, path.parent), "v1.0.0")
        self.assertEqual(requests, ["prod"])
        self.assertEqual(list(flow.services["prod"].publisher.objects.values()), [original])

    def test_rollback_preserves_infra(self):
        first = self.delivered(1)
        second = self.delivered(2)
        self.assertNotEqual(first.receipt.checksum, second.receipt.checksum)
        with self.assertRaises(ValueError):
            second.rollback(self.claims(second, "deploy"), "restore", first.receipt, 6)
        self.service.approve("restore", first.receipt, 10, rollback=True)
        with self.assertRaises(ValueError):
            first.rollback(self.claims(first, "deploy"), "restore", first.receipt, 6)
        self.assertEqual(second.rollback(self.claims(second, "deploy"), "restore", first.receipt, 7), 1)
        self.service.readback(1, first.receipt)
        self.state.verify(*second.applied)
        with self.assertRaises(ValueError):
            second.rollback(self.claims(second, "deploy"), "restore", first.receipt, 8)

    def test_identity_and_contract(self):
        run, path = self.run_for(1)
        for caller in (replace(run.caller, environment="hom", ref="refs/heads/release/0.1.0"),
                       replace(run.caller, ref="refs/heads/feature/test")):
            with self.assertRaises(ValueError):
                Delivery(RAW, caller, run.context, self.oidc, self.service, self.state)
        changed = RAW.replace(b"example-api-prod", b"other-function")
        for ctx in (run.context, replace(run.context, config_digest=sha256(changed).hexdigest())):
            with self.assertRaises(ValueError):
                Delivery(changed, run.caller, ctx, self.oidc, self.service, self.state)
        with self.assertRaises(ValueError):
            run.publish(self.claims(run, "deploy"), path, 2)
        with self.assertRaises(ValueError):
            run.publish(self.claims(run, "publish"), Path(os.environ["PACKAGE_2"]), 2)
        self.assertFalse(self.publisher.objects)

    def test_hom_isolated_from_prod(self):
        prod = self.delivered(1)
        config = yaml.safe_load(RAW)
        account = "111111111111"
        config["aws"]["hom"] = {"region": REGION, "roles": ROLES, "enabled": True,
                                "account": account, "lambda": {"function-name": "example-api-hom"}}
        raw = yaml.safe_dump(config).encode()
        caller = replace(prod.caller, ref="refs/heads/release/0.1.0", environment="hom")
        ctx = replace(prod.context, account=account, environment="hom", state_key="42/hom/api",
                      config_digest=sha256(raw).hexdigest())
        publisher = MockPublisher(replace(self.publisher.trusted, account=account, prefix="42/hom"))
        service = MockLambda(publisher, "example-api-hom", ROLES["deploy"])
        oidc = MockOIDC(account, REGION, ROLES)
        for ref in ("refs/heads/release/old", "release/1.0.0", "refs/heads/release/01.0.0"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                Delivery(raw, replace(caller, ref=ref), ctx, oidc, service, self.state)
        hom = Delivery(raw, caller, ctx, oidc, service, self.state)
        path = Path(os.environ["PACKAGE_1"])
        with self.assertRaises(ValueError):
            hom.publish(self.claims(prod, "publish"), path, 2)
        hom.publish(replace(self.claims(hom, "publish"), account=account), path, 2)
        hom.plan(replace(self.claims(hom, "plan"), account=account), ["create"], 3)
        self.assertIsNone(service.alias)
        self.service.readback(1, prod.receipt)
        self.state.verify(*prod.applied)

    def test_stage_order_and_replay(self):
        run, path = self.run_for(1)
        with self.assertRaises(ValueError):
            run.plan(self.claims(run, "plan"), ["create"], 2)
        claims = self.claims(run, "publish")
        receipt = run.publish(claims, path, 2)
        with self.assertRaises(ValueError):
            run.publish(claims, path, 2)
        saved = run.plan(self.claims(run, "plan"), ["create"], 3)
        with self.assertRaises(ValueError):
            run.deploy(self.claims(run, "deploy"), 3)
        self.state.approve("ok", run.context, saved, 10)
        with self.assertRaises(ValueError):
            run.apply(self.claims(run, "plan"), "ok", saved, 4)
        with self.assertRaises(ValueError):
            run.apply(self.claims(run, "apply"), "ok", saved + b" ", 4)
        run.apply(self.claims(run, "apply"), "ok", saved, 4)
        with self.assertRaises(ValueError):
            run.apply(self.claims(run, "apply"), "ok", saved, 5)
        self.service.approve(run.caller.run_attempt, receipt, 10)
        self.publisher.objects[receipt.key, receipt.version] = b"tampered"
        with self.assertRaises(ValueError):
            run.deploy(self.claims(run, "deploy"), 5)
        self.assertIsNone(self.service.alias)

    def test_drift_between_apply_and_deploy(self):
        run = self.delivered(1)
        other, path = self.run_for(2)
        other.publish(self.claims(other, "publish"), path, 6)
        saved = other.plan(self.claims(other, "plan"), ["update"], 7)
        self.state.approve("next", other.context, saved, 20)
        other.apply(self.claims(other, "apply"), "next", saved, 8)
        with self.assertRaisesRegex(ValueError, "unexpected applied plan"):
            run.deploy(self.claims(run, "deploy"), 9)
        self.assertEqual(self.service.alias, 1)
