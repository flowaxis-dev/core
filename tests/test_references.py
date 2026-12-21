from contextlib import closing
from functools import partial

from concurrent.futures import ThreadPoolExecutor
from base64 import b64encode
from dataclasses import replace
from itertools import combinations
import json
import shutil
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import subprocess
import tempfile
import unittest

from offline import reconciliation, references as refs, resumption as drill, transfer
from offline.witness import key_id
from tools.signed_evidence import sign_message


class OperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        keys = {}
        cls.seats = tuple("new-" + seat for seat in drill.ROSTER)
        cls.fresh = (*cls.seats, "review1", "review2")
        for name in (*cls.fresh, "original", "next", "left", "right", "witness", "spare", "backup"):
            key = cls.path / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)],
                           check=True)
            keys[name] = key.with_suffix(".pub").read_text()
        cls.keys = keys
        cls.original, cls.successor = keys["original"], keys["next"]
        cls.guardians = (keys["left"], keys["right"])
        cls.scope = ("a"*64, "b"*64)
        cls.records = [(b"first", b""), (b"second", b"")]
        first = refs.checkpoint(*cls.scope, 1, "", cls.original, cls.guardians, b"first")
        cls.initial = (None, sign_message(first, cls.path/"witness", refs.CUSTODY))
        prior = cls.prior = refs.receipt(first)
        mandate = refs.handover(*cls.scope, 2, prior, cls.original, cls.successor, "lost", cls.guardians)
        signatures = tuple(sign_message(mandate, cls.path/k, refs.HANDOVER) for k in ("left", "right"))
        acceptance = sign_message(mandate, cls.path/"next", refs.HANDOVER)
        cls.event = refs.Recovery(cls.successor, "lost", signatures, acceptance)
        second = refs.checkpoint(*cls.scope, 2, prior, cls.successor, cls.guardians, b"second", mandate)
        cls.proof = sign_message(second, cls.path/"witness", refs.CUSTODY)
        cls.custody = refs.Custody(keys["witness"], cls.guardians, (cls.initial, (cls.event, cls.proof)))
        cls.tip = refs.receipt(second)

    def verify(self, *, excluded=frozenset(), records=None, **changes):
        return refs._operators(*self.scope, self.original, self.records if records is None else records,
                               replace(self.custody, **changes), excluded, self.tip)

    def test_requires_two_guardians_and_successor(self):
        self.assertEqual(self.verify(), [self.original, self.successor])
        event = self.event
        a, b = event.approvals
        for bad in (replace(event, approvals=(a,)), replace(event, approvals=(a, a)),
                    replace(event, acceptance=b), replace(event, reason="planned"),
                    replace(event, reason="compromised"), replace(event, successor=self.original)):
            self.assertRaises(ValueError, self.verify, checkpoints=(self.initial, (bad, self.proof)))

    def test_roles_and_denials(self):
        for key in (*self.guardians, self.original, self.successor, self.custody.witness):
            self.assertRaises(ValueError, self.verify, excluded={key_id(key)})
        self.assertRaises(ValueError, self.verify, guardians=self.guardians[:1]*2)
        self.assertRaises(ValueError, self.verify, witness=self.guardians[0])

    def test_rollback_replay_and_witness_substitution(self):
        first, second = self.custody.checkpoints
        self.assertRaises(ValueError, self.verify, records=self.records[:1], checkpoints=(first,))
        self.assertRaises(ValueError, self.verify, checkpoints=(first,))
        self.assertRaises(ValueError, self.verify, checkpoints=(second, first))
        self.assertRaises(ValueError, self.verify, checkpoints=(first, (self.event, first[1])))
        self.assertRaises(ValueError, self.verify, records=self.records[::-1])
        self.assertRaises(ValueError, self.verify, records=self.records*2, checkpoints=(first, second)*2)

    def rotate(self, role, reason, *, version=2, previous=None, roster=("witness", "left", "right"),
               incoming="next", message=b"second"):
        previous = previous or self.prior
        index = refs.ROLES.index(role)
        witness, left, right = (self.keys[k] for k in roster)
        successor = self.keys[incoming]
        mandate = refs.succession(*self.scope, version, previous, self.original, witness, (left, right),
                                  message, role, successor, reason)
        names = ["original", *roster]
        if reason != "planned":
            names.remove(roster[index])
        approvals = tuple(sign_message(mandate, self.path/k, refs.SUCCESSION) for k in names)
        acceptance = sign_message(mandate, self.path/incoming, refs.SUCCESSION)
        change = refs.Succession(role, successor, reason, approvals, acceptance)
        updated = list(roster)
        updated[index] = incoming
        signer, a, b = updated
        body = refs.checkpoint(*self.scope, version, previous, self.original, (self.keys[a], self.keys[b]),
                               message, mandate)
        return (change, sign_message(body, self.path/signer, refs.CUSTODY)), refs.receipt(body), updated

    def replay(self, steps, tip, records=None):
        custody = replace(self.custody, checkpoints=(self.initial, *steps))
        return refs._operators(*self.scope, self.original, records or self.records, custody, set(), tip)

    def test_witness_and_guardian_successions(self):
        for role in refs.ROLES:
            for reason in ("planned", "lost", "compromised"):
                with self.subTest(role=role, reason=reason):
                    step, tip, _ = self.rotate(role, reason)
                    self.assertEqual(self.replay([step], tip), [self.original]*2)
                    self.assertRaises(ValueError, self.replay, [step], self.prior)

    def test_quorum_scope_and_freshness(self):
        (change, proof), tip, _ = self.rotate("guardian-1", "lost")
        votes = change.approvals
        for invalid in (replace(change, approvals=votes[:-1]), replace(change, approvals=votes+votes[:1]),
                        replace(change, approvals=votes[::-1]), replace(change, acceptance=votes[0]),
                        replace(change, role="guardian-2"), replace(change, reason="compromised"),
                        replace(change, successor=self.original), replace(change, reason="unknown")):
            self.assertRaises(ValueError, self.replay, [(invalid, proof)], tip)
        self.assertRaises(ValueError, self.replay, [(change, proof)], tip, [self.records[0], (b"other", b"")])
        (planned, sig), head, _ = self.rotate("guardian-2", "planned")
        partial = replace(planned, approvals=planned.approvals[:3])
        self.assertRaises(ValueError, self.replay, [(partial, sig)], head)

    def test_retired_witness_and_recovery_with_updated_guardians(self):
        first, tip, roles = self.rotate("witness", "compromised")
        second, head, roles = self.rotate("guardian-1", "planned", version=3, previous=tip,
                                          roster=roles, incoming="spare", message=b"third")
        records = self.records + [(b"third", b""), (b"fourth", b"")]
        retired, bad, _ = self.rotate("guardian-2", "lost", version=4, previous=head,
                                      roster=roles, incoming="witness", message=b"fourth")
        self.assertRaises(ValueError, self.replay, [first, second, retired], bad, records)
        guardians = (self.keys["spare"], self.keys["right"])
        mandate = refs.handover(*self.scope, 4, head, self.original, self.keys["backup"], "lost", guardians)
        votes = tuple(sign_message(mandate, self.path/k, refs.HANDOVER) for k in ("spare", "right"))
        change = refs.Recovery(self.keys["backup"], "lost", votes,
                               sign_message(mandate, self.path/"backup", refs.HANDOVER))
        body = refs.checkpoint(*self.scope, 4, head, change.successor, guardians, b"fourth", mandate)
        proof = sign_message(body, self.path/"next", refs.CUSTODY)
        steps = [first, second, (change, proof)]
        self.assertEqual(self.replay(steps, refs.receipt(body), records)[-1], change.successor)
        for old in ((change, sign_message(body, self.path/"witness", refs.CUSTODY)),
                    (replace(change, approvals=(sign_message(mandate, self.path/"left", refs.HANDOVER),
                                                votes[1])), proof)):
            self.assertRaises(ValueError, self.replay, [first, second, old], refs.receipt(body), records)

    def incident(self):
        # Keep the role and copy checks isolated. test_archive exercises complete replay.
        archive = SimpleNamespace(version=2, head="c"*96, coverage="d"*96)
        mock = patch("offline.reconciliation.inspect_references", return_value=archive)
        mock.start()
        self.addCleanup(mock.stop)
        policy = json.dumps(dict(custodians={})).encode()
        data = json.dumps([b64encode(policy).decode()]).encode()
        trust = dict(identity=self.scope[0], reviewers={}, revoked=set())
        args = dict(data=data, approvals=(), trust=trust, policy_head=self.scope[1], operator=self.original,
                    custody=self.custody, expected_receipt=self.tip, roots=(), seals=(), records=self.records,
                    keepers=(self.keys["spare"], self.keys["backup"]))
        body = reconciliation.deposit(**args)
        copies = [(body, sign_message(body, self.path / k, reconciliation.DOMAIN)) for k in ("spare", "backup")]
        return dict(args, copies=copies, expected_deposit=refs.receipt(body), unavailable=("operator", "witness"))

    def test_loss_combinations_remain_frozen(self):
        args = self.incident()
        for count in (2, 3, 4):
            for roles in combinations(reconciliation.SEATS, count):
                result = reconciliation.reconcile(**dict(args, unavailable=roles))
                self.assertIsInstance(result, reconciliation.FrozenHistory)
                self.assertEqual(tuple(role for role, _ in result.unavailable), roles)
        for roles in ((), ("operator",), ("operator", "operator"), ("operator", "other")):
            self.assertRaises(ValueError, reconciliation.reconcile, **dict(args, unavailable=roles))

    def test_missing_divergent_or_stale_deposits(self):
        args = self.incident()
        a, b = args["copies"]
        other = b"other"
        signed = sign_message(other, self.path / "backup", reconciliation.DOMAIN)
        for copies in ([], [a], [a, b, a], [b, a], [a, a], [a, (other, signed)]):
            self.assertRaises(ValueError, reconciliation.reconcile, **dict(args, copies=copies))
        self.assertRaises(ValueError, reconciliation.reconcile, **dict(args, expected_deposit="0"*96))

    def test_keeper_separation(self):
        args = self.incident()
        for name in ("original", "next", "left", "right", "witness", "backup"):
            keepers = (self.keys[name], self.keys["backup"])
            with self.assertRaisesRegex(ValueError, "independent keepers"):
                reconciliation.reconcile(**dict(args, keepers=keepers))
        args["trust"]["revoked"].add(key_id(self.keys["backup"]))
        self.assertRaises(ValueError, reconciliation.reconcile, **args)

    def prepare_drill(self, courier=None):
        history = self.incident()
        target = "f"*64
        roster = tuple(self.keys[k] for k in self.seats)
        approvers = tuple(self.keys[k] for k in self.fresh[-2:])
        path = self.path / self._testMethodName
        keeper = self.path / "keeper"
        keeper.mkdir(exist_ok=True)
        path = drill.provision(path, approvers, anchor=path.with_suffix(".anchor"), custody=keeper/path.name,
                               transfer=courier)
        args = (history, target, roster, approvers)
        message = drill.proposal(*args, ledger=path)
        approvals = self.sign(message, self.fresh[-2:], drill.ENROLL)
        acceptances = self.sign(message, self.seats, drill.ACCEPT)
        return (path, *args), approvals, acceptances

    def sign(self, message, names, domain):
        return tuple(sign_message(message, self.path / name, domain) for name in names)

    def test_drill_requires_fresh_identity_and_roles(self):
        (_, history, target, roster, reviewers), _, _ = self.prepare_drill()
        for identity, keys in ((self.scope[0], roster), ("bad", roster), (target, roster[:-1]),
                               (target, roster[:1]*6), (target, reviewers+roster[2:])):
            self.assertRaises(ValueError, drill.proposal, history, identity, keys, reviewers)
        for old in self.keys.keys() - set(self.fresh):
            self.assertRaises(ValueError, drill.proposal, history, target, (self.keys[old], *roster[1:]), reviewers)

    def test_drill_cannot_use_report_or_substitute_approvers(self):
        args, approvals, acceptances = self.prepare_drill()
        for votes, accepts in (((), acceptances), (approvals[:1]*2, acceptances),
                               (approvals, acceptances[:-1]), (approvals, acceptances[::-1])):
            self.assertRaises(ValueError, drill.enroll, *args, votes, accepts)
        swapped = (*args[:-1], args[-1][::-1])
        message = drill.proposal(*swapped[1:], ledger=args[0])
        with self.assertRaisesRegex(ValueError, "unexpected decision keys"):
            drill.enroll(*swapped, self.sign(message, self.fresh[-2:][::-1], drill.ENROLL),
                         self.sign(message, self.seats, drill.ACCEPT))
        args[1]["copies"] = args[1]["copies"][:1]
        self.assertRaises(ValueError, drill.enroll, *args, approvals, acceptances)

    def test_drill_requires_separate_release_and_stable_incident(self):
        args, votes, accepts = self.prepare_drill()
        self.assertRaises(ValueError, drill.simulate, *args, votes, accepts[:2])
        challenge = drill.enroll(*args, votes, accepts)
        self.assertRaises(ValueError, drill.enroll, *args, votes, accepts)
        release = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proof = self.sign(challenge, self.seats[:2], drill.PROBE)
        for bad, keys in ((votes, proof), (release, accepts[:2]), (release[:1], proof),
                          (release, proof[::-1])):
            self.assertRaises(ValueError, drill.simulate, *args, bad, keys)
        changed = dict(args[1], unavailable=("guardian-1", "guardian-2"))
        self.assertRaises(ValueError, drill.simulate, args[0], changed, *args[2:], release, proof)
        result = drill.simulate(*args, release, proof)
        self.assertEqual(json.loads(result)[-2:], ["simulated", "source-frozen"])
        complete = (*args, votes, accepts, release, proof)
        self.assertEqual(drill.inspect(*complete, expected_result=refs.receipt(result)), result)
        self.assertRaises(ValueError, drill.inspect, *complete, expected_result="0"*96)
        self.assertRaises(ValueError, drill.simulate, *args, release, proof)

    def test_only_one_concurrent_drill_completes(self):
        args, votes, accepts = self.prepare_drill()
        challenge = drill.enroll(*args, votes, accepts)
        release = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)

        def attempt(_):
            try:
                drill.simulate(*args, release, proofs)
                return True
            except ValueError as error:
                self.assertIn("consumed", str(error))
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, range(2))), 1)

    def test_restored_ledger_or_anchor_blocks_replay(self):
        args, approvals, accepts = self.prepare_drill()
        ledger = args[0]
        challenge = drill.enroll(*args, approvals, accepts)
        pending = ledger.path.with_suffix(".pending")
        old_anchor = ledger.anchor.with_suffix(".previous")
        shutil.copyfile(ledger.path, pending)
        shutil.copyfile(ledger.anchor, old_anchor)
        old_keeper = ledger.custody.with_suffix(".previous")
        shutil.copyfile(ledger.custody, old_keeper)
        releases = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)
        result = drill.simulate(*args, releases, proofs)
        tip = drill.custody_tip(ledger.custody)
        pair = replace(ledger, path=pending, anchor=old_anchor)
        for stale in (replace(ledger, path=pending), replace(ledger, anchor=old_anchor), pair,
                      replace(ledger, custody=old_keeper), replace(pair, custody=old_keeper, expected_tip=tip)):
            with self.assertRaisesRegex(ValueError, "diverges"):
                drill.simulate(stale, *args[1:], releases, proofs)
            self.assertRaises(ValueError, drill.recover, stale, *args[1:], approvals, accepts, releases, proofs)
        self.assertRaises(ValueError, drill.inspect, ledger.path, *args[1:], approvals, accepts,
                          releases, proofs, expected_result=refs.receipt(result))

    def test_missing_or_substituted_database(self):
        args, approvals, accepts = self.prepare_drill()
        ledger = args[0]
        missing = ledger.path.with_suffix(".missing")
        other = drill.provision(ledger.path.with_suffix(".other"), args[-1],
                                anchor=ledger.path.with_suffix(".other-anchor"), custody=ledger.custody.with_suffix(".other"))
        for invalid in (replace(ledger, custody=None), replace(ledger, custody=other.custody),
                        replace(ledger, custody=ledger.custody.with_suffix(".missing")),
                        replace(ledger, custody=ledger.anchor), replace(ledger, anchor=missing), replace(ledger, path=missing),
                        replace(ledger, path=other.path), replace(ledger, anchor=other.anchor), other):
            self.assertRaises(ValueError, drill.enroll, invalid, *args[1:], approvals, accepts)
        self.assertFalse(missing.exists())
        with closing(sqlite3.connect(ledger.path)) as db, db:
            db.execute("CREATE TABLE unexpected(x)")
        self.assertRaises(ValueError, drill.enroll, *args, approvals, accepts)

    def test_interrupted_transitions_and_lost_acknowledgements(self):
        args, approvals, accepts = self.prepare_drill()
        original = drill._checkpoint

        def interrupted(db):
            original(db)
            raise OSError("interrupted before commit")

        with patch.object(drill, "_checkpoint", side_effect=interrupted):
            self.assertRaises(OSError, drill.enroll, *args, approvals, accepts)
        self.assertRaises(ValueError, drill.recover, *args, approvals, accepts)
        challenge = drill.enroll(*args, approvals, accepts)
        self.assertEqual(challenge, drill.recover(*args, approvals, accepts))
        releases = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)
        with patch.object(drill, "_checkpoint", side_effect=interrupted):
            self.assertRaises(OSError, drill.simulate, *args, releases, proofs)
        self.assertEqual(challenge, drill.recover(*args, approvals, accepts))
        result = drill.simulate(*args, releases, proofs)
        self.assertRaises(ValueError, drill.recover, *args, approvals, accepts)
        self.assertEqual(result, drill.recover(*args, approvals, accepts, releases, proofs))
        self.assertRaises(ValueError, drill.simulate, *args, releases, proofs)

    def test_custody_pin_and_no_downgrade(self):
        args, votes, accepts = self.prepare_drill()
        ledger = args[0]
        start = drill.custody_tip(ledger.custody)
        with closing(sqlite3.connect(ledger.custody)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT OR REPLACE INTO receipts VALUES (1, 'replacement')")
        challenge = drill.enroll(replace(ledger, expected_tip=start), *args[1:], votes, accepts)
        with self.assertRaisesRegex(ValueError, "retained"):
            drill.recover(replace(ledger, expected_tip=start), *args[1:], votes, accepts)
        current = replace(ledger, expected_tip=drill.custody_tip(ledger.custody))
        self.assertEqual(challenge, drill.recover(current, *args[1:], votes, accepts))
        with self.assertRaisesRegex(ValueError, "custody required"):
            drill.inspect(replace(ledger, custody=None), *args[1:], votes, accepts, (), (), expected_result="0"*96)

    def test_supervisor_history_is_bound_even_when_latest_matches(self):
        args, votes, accepts = self.prepare_drill()
        ledger = args[0]
        drill.enroll(*args, votes, accepts)
        with closing(sqlite3.connect(ledger.anchor)) as db, db:
            db.execute("INSERT OR REPLACE INTO states VALUES (1, 'unrelated')")
        with self.assertRaisesRegex(ValueError, "diverges"):
            drill.recover(*args, votes, accepts)

    def courier(self):
        path = self.path / (self._testMethodName + ".independent")
        return transfer.Transfer(transfer.provision(path), partial(transfer.exchange, path))

    def test_transfer_reconciles_initial_commit(self):
        courier = self.courier()
        path = self.path / self._testMethodName
        keeper = self.path / "keeper"
        keeper.mkdir(exist_ok=True)
        ledger = drill.Ledger(path, path.with_suffix(".anchor"), courier.identity, keeper/path.name,
                              transfer=courier)

        def interrupt(action, *fields):
            if action == "confirm":
                raise TimeoutError
            return courier.exchange(action, *fields)

        with self.assertRaises(TimeoutError):
            self.prepare_drill(replace(courier, exchange=interrupt))
        keys = tuple(self.keys[name] for name in self.fresh[-2:])
        self.assertRaises(ValueError, drill.recover_provision, ledger, keys[::-1])
        self.assertEqual(drill.recover_provision(ledger, keys), ledger)

    def test_transfer_lost_request_and_lost_response(self):
        courier = self.courier()
        args, votes, accepts = self.prepare_drill(courier)
        ledger = args[0]

        def interrupt(action, identity, seq, previous, tip, *extra):
            if action == "confirm" and seq == 2:
                raise TimeoutError
            reply = courier.exchange(action, identity, seq, previous, tip, *extra)
            if action == "confirm" and seq == 3:
                raise TimeoutError
            return reply

        faulty = replace(ledger, transfer=replace(courier, exchange=interrupt))
        self.assertRaises(TimeoutError, drill.enroll, faulty, *args[1:], votes, accepts)
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            drill.enroll(*args, votes, accepts)
        self.assertRaises(ValueError, drill.recover, replace(ledger, transfer=None), *args[1:], votes, accepts)
        challenge = drill.recover(*args, votes, accepts)
        self.assertRaises(ValueError, drill.recover_provision, ledger, args[-1])
        releases = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)
        stale = replace(ledger, path=ledger.path.with_suffix(".old"), anchor=ledger.anchor.with_suffix(".prev"),
                        custody=ledger.custody.with_suffix(".backup"))
        for name in ("path", "anchor", "custody"):
            shutil.copyfile(getattr(ledger, name), getattr(stale, name))
        self.assertRaises(TimeoutError, drill.simulate, faulty, *args[1:], releases, proofs)
        result = drill.recover(*args, votes, accepts, releases, proofs)
        self.assertEqual(result, drill.inspect(*args, votes, accepts, releases, proofs,
                                               expected_result=refs.receipt(result)))
        self.assertRaises(ValueError, drill.recover, stale, *args[1:], votes, accepts)
        self.assertRaises(ValueError, drill.simulate, *args, releases, proofs)

    def test_transfer_prepared_without_local_commit_freezes(self):
        courier = self.courier()
        args, votes, accepts = self.prepare_drill(courier)

        def wrong_ack(*request):
            reply = courier.exchange(*request)
            return reply if request[0] == "check" else reply[:-1]

        faulty = replace(args[0], transfer=replace(courier, exchange=wrong_ack))
        with self.assertRaisesRegex(ValueError, "acknowledgement"):
            drill.enroll(faulty, *args[1:], votes, accepts)
        with self.assertRaisesRegex(ValueError, "divergent"):
            drill.enroll(*args, votes, accepts)

    def test_transfer_rejects_forks_and_gaps(self):
        courier = self.courier()
        first = (courier.identity, 1, None, "a"*96)
        courier.exchange("prepare", *first)
        courier.exchange("prepare", *first)
        self.assertRaises(ValueError, courier.exchange, "prepare", courier.identity, 1, None, "b"*96)
        self.assertRaises(ValueError, courier.exchange, "confirm", "0"*64, *first[1:])
        self.assertRaises(ValueError, courier.exchange, "prepare", courier.identity, 2, "a"*96, "b"*96)
        courier.exchange("confirm", *first)
        self.assertRaises(ValueError, courier.exchange, "prepare", courier.identity, 2, "c"*96, "b"*96)
        self.assertRaises(ValueError, courier.exchange, "prepare", courier.identity, 3, "a"*96, "b"*96)

    def test_reserved_bootstrap_only_on_empty_original_files(self):
        courier = self.courier()
        path = self.path / self._testMethodName
        anchor = path.with_suffix(".anchor")
        keeper = self.path / "keeper"
        keeper.mkdir(exist_ok=True)
        ledger = drill.Ledger(path, anchor, courier.identity, keeper/path.name, transfer=courier)
        keys = tuple(self.keys[name] for name in self.fresh[-2:])

        def fault(*request):
            courier.exchange(*request)
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            drill.provision(path, keys, anchor=anchor, custody=ledger.custody,
                            transfer=replace(courier, exchange=fault))
        self.assertRaises(ValueError, drill.reconcile_provision, ledger, keys[::-1])
        self.assertEqual(drill.reconcile_provision(ledger, keys), ledger)
        self.assertRaises(ValueError, drill.reconcile_provision, ledger, keys)
        self.assertEqual(drill.recover_provision(ledger, keys), ledger)

    def test_reserved_enrollment_and_probe_resume_only_exact_transition(self):
        courier = self.courier()
        args, votes, accepts = self.prepare_drill(courier)
        ledger = args[0]
        prepared = []

        def fault(*request):
            response = courier.exchange(*request)
            if request[0] == "prepare":
                prepared.append(request)
                raise TimeoutError
            return response

        broken = replace(ledger, transfer=replace(courier, exchange=fault))
        self.assertRaises(ValueError, drill.enroll, *args, votes, accepts, reserved=True)
        self.assertRaises(TimeoutError, drill.enroll, broken, *args[1:], votes, accepts)
        self.assertRaises(ValueError, drill.enroll, *args, votes[::-1], accepts, reserved=True)

        def altered(*request):
            return "0"*64 if request[0] == "nonce" else courier.exchange(*request)

        wrong = replace(ledger, transfer=replace(courier, exchange=altered))
        self.assertRaises(ValueError, drill.enroll, wrong, *args[1:], votes, accepts, reserved=True)
        challenge = drill.enroll(*args, votes, accepts, reserved=True)
        self.assertEqual(json.loads(challenge)[2], prepared[0][5])
        self.assertEqual(drill.custody_tip(ledger.custody), prepared[0][4])
        releases = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)
        self.assertRaises(ValueError, drill.simulate, *args, releases, proofs, reserved=True)
        self.assertRaises(TimeoutError, drill.simulate, broken, *args[1:], releases, proofs)
        self.assertRaises(ValueError, drill.simulate, *args, releases[::-1], proofs, reserved=True)
        self.assertRaises(ValueError, drill.simulate, *args, releases, proofs)
        result = drill.simulate(*args, releases, proofs, reserved=True)
        self.assertEqual(drill.custody_tip(ledger.custody), prepared[1][4])
        self.assertEqual(drill.recover(*args, votes, accepts, releases, proofs), result)
        self.assertRaises(ValueError, drill.simulate, *args, releases, proofs, reserved=True)
        self.assertRaises(ValueError, courier.exchange, "reserved", *prepared[1][1:])

    def test_reserved_cannot_fill_missing_nonce_or_change_it(self):
        courier = self.courier()
        req = (courier.identity, 1, None, "a"*96)
        courier.exchange("prepare", *req)
        self.assertRaises(ValueError, courier.exchange, "nonce", *req[:3], None)
        self.assertRaises(ValueError, courier.exchange, "prepare", *req, "b"*64)
        courier.exchange("confirm", *req)
        nxt = (courier.identity, 2, req[3], "c"*96)
        courier.exchange("prepare", *nxt, "d"*64)
        self.assertRaises(ValueError, courier.exchange, "prepare", *nxt, "e"*64)
        self.assertRaises(ValueError, courier.exchange, "reserved", *req)
        self.assertRaises(ValueError, courier.exchange, "nonce", courier.identity, 2, "0"*96, None)
        self.assertEqual(courier.exchange("nonce", *nxt[:3], None), "d"*64)

    def test_concurrent_reserved_completion_rejects_restored_predecessor(self):
        courier = self.courier()
        args, votes, accepts = self.prepare_drill(courier)
        ledger = args[0]
        challenge = drill.enroll(*args, votes, accepts)
        releases = self.sign(challenge, self.fresh[-2:], drill.RESUME)
        proofs = self.sign(challenge, self.seats[:2], drill.PROBE)
        stale = replace(ledger, path=ledger.path.with_suffix(".before"), anchor=ledger.anchor.with_suffix(".old"),
                        custody=ledger.custody.with_suffix(".old"))
        for name in ("path", "anchor", "custody"):
            shutil.copyfile(getattr(ledger, name), getattr(stale, name))

        def stop(*request):
            reply = courier.exchange(*request)
            if request[0] == "prepare":
                raise TimeoutError
            return reply

        broken = replace(ledger, transfer=replace(courier, exchange=stop))
        self.assertRaises(TimeoutError, drill.simulate, broken, *args[1:], releases, proofs)

        def complete(_):
            try:
                return drill.simulate(*args, releases, proofs, reserved=True)
            except ValueError as error:
                self.assertIn("consumed", str(error))

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(complete, range(2)))
        self.assertEqual(results.count(None), 1)
        with self.assertRaisesRegex(ValueError, "divergent receipt"):
            drill.simulate(stale, *args[1:], releases, proofs, reserved=True)
        self.assertIn(drill.recover(*args, votes, accepts, releases, proofs), results)
