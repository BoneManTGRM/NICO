"""Isolated synthetic SQL transactions. No worker, provider or policy loaded."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nico import comprehensive_api_routes as routes
from nico import declared_python_policy_v2 as policy
from nico.comprehensive_run_record import _record_hash
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_capability_registry import execution_plan
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore, ComprehensiveRunConflict
from nico import controlled_intake_v2 as controlled
from nico.controlled_intake_v2 import Approval, ControlledIntake, Pins, Requester
from nico.self_serve_candidate.github_requester_standing import Standing
from nico.self_serve_candidate.intake_binding import bind_verified_intake
from nico.self_serve_candidate.ordinary_intake import VerifiedOrdinaryRequest
from nico.self_serve_candidate.run_identity import new_requester_run_id

PINS = Pins("2"*40, "3"*64, "4"*40, "5"*40, "6"*64)
PAYLOAD = dict(repository="BoneManTGRM/NICO", expected_commit_sha="1"*40,
               customer_id="github-user-1", project_id="github-repository-4", authorized=True,
               authorization_confirmed=True)


def fixture(hold, *, store=None):
    return Approval(hold, "7"*64, PINS.deployment_commit, PINS.deployment_tree,
                    datetime.now(UTC) + timedelta(minutes=1))


class HeldIntake(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = ComprehensiveRunStore(lambda: sqlite3.connect(Path(folder.name) / "test.db"))
        self.store.ensure_schema()
        self.service = ComprehensiveRunService(self.store, {
            entry["capability"]: self.fail for entry in execution_plan()
        })
        controller = ComprehensiveApiController(self.service)
        state = SimpleNamespace(comprehensive_api_controller=controller)
        self.request = SimpleNamespace(app=SimpleNamespace(state=state))
        self.production_verifier = policy.verify_hold
        self.enterContext(patch.object(policy, "verify_hold", fixture))
        standing = Standing(1, 2, 3, 4)
        binding = bind_verified_intake(
            new_requester_run_id(bytes(range(32))), authority=standing, source_commit="1"*40,
            full_name="Offline Operator", permission_attested=True, terms_revision="v1")
        self.verified = VerifiedOrdinaryRequest(binding, standing, "1"*40, "BoneManTGRM/NICO", "en")
        self.check = self.enterContext(patch.object(Requester, "check", return_value=self.verified))
        grant = ("a"*64, datetime.now(UTC) + timedelta(minutes=1), "b"*64)
        self.commission = self.enterContext(patch.object(
            controlled, "_commission", return_value=nullcontext(grant)))
        self.operator = ControlledIntake(self.service, fixture, Requester(self.verified, None, None))
        self.hold = self.operator.reserve(PAYLOAD, pins=PINS)

    def test_binding_survives_approval_and_terminal_compaction(self):
        self.assertEqual(self.hold.run_id, self.verified.binding.run_id)
        self.operator.start(self.hold)
        payload = self.service.load_public_intake(self.hold.run_id)["payload"]
        self.assertEqual(payload["requester_binding"], self.verified.fields())
        self.assertEqual(payload["_v2_start"]["qualification_receipt"], "b"*64)
        self.assertEqual(payload["_v2_start"]["grant_id"], "a"*64)
        self.assertNotIn("human_evidence", payload)

    def test_compacted_reservation_still_owns_run_id(self):
        record = self.operator.start(self.hold)
        # Check the reservation guard independently of run-table uniqueness.
        with self.store._connection() as connection, self.assertRaises(ComprehensiveRunConflict):
            controlled.commit_start(connection.cursor(), "?", record["identity"], None, self.store)

    def test_approval_without_exact_start_grant_rolls_back(self):
        self.commission.side_effect = PermissionError("missing grant")
        with self.assertRaises(PermissionError):
            self.operator.start(self.hold)
        self.assertEqual(self.service.load_public_intake(self.hold.run_id)["status"], "held")
        with self.assertRaises(routes.ComprehensiveRunNotFound):
            self.store.load(self.hold.run_id)

    def test_wrong_requester_and_wrong_ledger(self):
        self.check.return_value = replace(self.verified, authority=Standing(5, 2, 3, 4))
        with self.assertRaises(ComprehensiveRunConflict):
            self.operator.start(self.hold)
        self.commission.assert_not_called()
        decision = fixture(self.hold)
        changed = replace(decision, hold=replace(self.hold, evidence_ledger_id="other"))
        self.assertNotEqual(controlled.start_scope(decision), controlled.start_scope(changed))

    def test_duplicate_reserve(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            retry = list(pool.map(lambda _: self.operator.reserve(PAYLOAD, pins=PINS), range(3)))
        self.assertEqual(retry, [self.hold] * 3)
        self.operator.start(self.hold)
        with self.assertRaises(ComprehensiveRunConflict):
            self.operator.reserve(PAYLOAD, pins=PINS)

    def test_disabled_and_bad_input(self):
        with self.assertRaises(ComprehensiveRunConflict):
            ControlledIntake(self.service).reserve(PAYLOAD, pins=PINS)
        with self.assertRaises(ComprehensiveRunConflict):
            ControlledIntake(self.service).start(self.hold)
        for extra in ({"run_id": self.hold.run_id}, {"evidence_ledger_id": "other"},
                      {"expected_commit_sha": "0"*40}, {"repository": "owner/other"}):
            with self.assertRaises(ComprehensiveRunConflict):
                self.operator.reserve({**PAYLOAD, **extra}, pins=PINS)
        for pins in (replace(PINS, policy="v1"), replace(PINS, source_sha256="bad")):
            with self.assertRaises(ComprehensiveRunConflict):
                self.operator.reserve(PAYLOAD, pins=pins)

    def test_unconfigured_verifier_and_unrecognized_callback_cannot_admit(self):
        with patch.object(policy, "verify_hold", self.production_verifier):
            for callback in (self.production_verifier, fixture):
                with self.assertRaises(ComprehensiveRunConflict):
                    replace(self.operator, verify=callback).start(self.hold)
        self.assertEqual(self.store.load_public_intake(self.hold.run_id)["status"], "held")

    def test_existing_run_cannot_move_to_held_ledger(self):
        run = self.service.start(run_id="comprun_" + "8"*32, repository=self.hold.repository,
                                 commit_sha=self.hold.commit_sha, authorized=True,
                                 evidence_ledger_id="ledger_comprehensive_" + "8"*32,
                                 customer_id=self.hold.customer_id, project_id=self.hold.project_id)
        revision = run["revision"]
        run["revision"] += 1
        run["identity"]["evidence_ledger_id"] = self.hold.evidence_ledger_id
        run["integrity_sha256"] = _record_hash(run)
        with self.assertRaises(ComprehensiveRunConflict):
            self.store.save(run, expected_revision=revision)

    def test_no_lease_or_public_takeover_or_direct_create(self):
        hold = self.hold
        run = hold.run_id
        with patch.object(routes, "_execute_public_intake_reservation", side_effect=AssertionError):
            with self.assertRaises(routes.ComprehensiveRunNotFound):
                routes._reserved_public_intake_status(self.request, run)
            with self.assertRaises(ComprehensiveRunConflict):
                routes._intake(self.request, {**PAYLOAD, "run_id": run})
        row = self.service.load_public_intake(run)
        self.assertEqual((row["status"], row["lease_id"], row["attempt_count"]), ("held", "", 0))
        claim = self.service.reserve_public_intake(run_id=run, request_sha256=hold.request_sha256,
                                                    payload=row["payload"], now_epoch=1e12)
        self.assertFalse(claim["lease_owner"])
        for lease in ("", "stale"):
            self.assertFalse(self.service.heartbeat_public_intake(
                run_id=run, lease_id=lease, lease_until_epoch=1e12))
            self.assertFalse(self.service.complete_public_intake(
                run_id=run, lease_id=lease, commit_sha=hold.commit_sha))
        for direct_id in (run, "comprun_" + "8"*32):
            with self.assertRaises(ComprehensiveRunConflict):
                self.service.start(run_id=direct_id, repository=hold.repository,
                                   commit_sha=hold.commit_sha, evidence_ledger_id=hold.evidence_ledger_id,
                                   customer_id=hold.customer_id, project_id=hold.project_id, authorized=True)
        with self.assertRaises(routes.ComprehensiveRunNotFound):
            self.store.load(run)

    def test_denial_and_rollback(self):
        hold = self.hold
        good = fixture(hold)
        for result in (None, True, replace(good, decision_sha256=""),
                       replace(good, live_commit="a"*40), replace(good, live_tree="b"*40),
                       replace(good, expires_at=datetime.now(UTC)),
                       replace(good, hold=replace(hold, evidence_ledger_id="wrong")),
                       replace(good, hold=replace(hold, pins=replace(PINS, qualification_sha256="8"*64)))):
            with patch.object(policy, "verify_hold", return_value=result) as reader:
                with self.assertRaises(ComprehensiveRunConflict):
                    replace(self.operator, verify=reader).start(hold)
        def interrupted(_, *, store):
            raise InterruptedError
        with patch.object(policy, "verify_hold", interrupted), self.assertRaises(InterruptedError):
            replace(self.operator, verify=interrupted).start(hold)
        self.assertEqual(self.service.load_public_intake(hold.run_id)["status"], "held")
        with self.assertRaises(routes.ComprehensiveRunNotFound):
            self.store.load(hold.run_id)
        self.assertEqual(self.operator.start(hold)["status"], "ready")

    def test_failed_terminal_write_does_not_publish_run(self):
        with self.store._connection() as connection:
            connection.execute("""
                CREATE TRIGGER abort_admission BEFORE UPDATE ON nico_comprehensive_intake_reservations
                WHEN NEW.status = 'accepted' BEGIN SELECT RAISE(ABORT, 'interrupted'); END;
            """)
            connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.operator.start(self.hold)
        self.assertEqual(self.store.load_public_intake(self.hold.run_id)["status"], "held")
        with self.assertRaises(routes.ComprehensiveRunNotFound):
            self.store.load(self.hold.run_id)

    def test_only_accepted_decision_can_be_replayed(self):
        h = self.hold
        pins = h.pins
        approved = fixture(h)
        selected = SimpleNamespace(
            run=SimpleNamespace(run_id=h.run_id, evidence_ledger_id=h.evidence_ledger_id,
                                repository=h.repository, project_id=h.project_id, customer_id=h.customer_id,
                                commit_sha=h.commit_sha, snapshot_tree_sha=pins.tree_sha),
            source_sha256=pins.source_sha256, qualification_sha256=pins.qualification_sha256,
            request_sha256=h.request_sha256, deployed_commit_sha=pins.deployment_commit,
            deployed_tree_sha=pins.deployment_tree, expires_at=approved.expires_at,
            decision_sha256=approved.decision_sha256, intake_store=self.store,
        )
        self.assertFalse(policy._accepted(selected))
        with patch.object(policy, "verify_hold", return_value=approved) as reader:
            replace(self.operator, verify=reader).start(h)
        self.assertTrue(policy._accepted(selected))
        selected.request_sha256 = "sha256:" + "e"*64
        self.assertFalse(policy._accepted(selected))

    def test_single_commit_and_recovery(self):
        hold = self.hold
        def attempt(_):
            try:
                return self.operator.start(hold)["status"]
            except ComprehensiveRunConflict:
                return "denied"
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(attempt, range(4)))
        self.assertEqual(outcomes.count("ready"), 1)
        self.assertEqual(attempt(None), "denied")
        row = self.store.load_public_intake(hold.run_id)
        self.assertEqual(row["status"], "accepted")
        self.assertEqual(row["payload"]["_controlled_v2"]["decision_sha256"], "7"*64)
        record = self.store.load(hold.run_id)
        self.assertEqual(record["identity"]["evidence_ledger_id"], hold.evidence_ledger_id)
        self.assertEqual(record["identity"]["commit_sha"], hold.commit_sha)
        self.assertEqual(record["stage_results"], {})

    def test_normal_intake_keeps_lease(self):
        prepared = routes._prepare_public_intake_reservation_payload(PAYLOAD)
        row = routes._reserve_prepared_public_intake(self.request, prepared)
        self.assertTrue(row["lease_owner"])
        self.assertEqual(row["status"], "acquiring")
        record = self.service.start(
            run_id=row["run_id"], repository=prepared["repository"],
            commit_sha=prepared["expected_commit_sha"], authorized=True,
            evidence_ledger_id=prepared["evidence_ledger_id"],
            customer_id=prepared["customer_id"], project_id=prepared["project_id"],
        )
        self.assertEqual(record["status"], "ready")
        self.assertTrue(self.service.complete_public_intake(
            run_id=row["run_id"], lease_id=row["lease_id"], commit_sha=prepared["expected_commit_sha"]))
