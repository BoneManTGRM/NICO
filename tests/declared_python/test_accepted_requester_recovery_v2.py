"""Local admission boundaries only. No provider, assessment, dispatch or report."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import Request
from nico import comprehensive_api_routes as routes
from nico import controlled_intake_v2 as controlled
from nico import declared_python_policy_v2 as policy
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_run_store import ComprehensiveRunConflict
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.self_serve_candidate.github_requester_standing import Standing
from nico.self_serve_candidate.ordinary_intake import (
    OrdinaryIntakeDenied, accept_ordinary_request, compose_requester_intent,
)
from nico.self_serve_candidate.pending_intake import PendingIntake
from nico.self_serve_candidate.run_identity import new_requester_run_id


class RecoverAccepted(TestCase):
    def setUp(self):
        self.run_id = new_requester_run_id(bytes(range(32)))
        self.intake = PendingIntake("BoneManTGRM/NICO", "Offline Operator", True, "v1", "es-MX")
        self.actor = Standing(1, 2, 3, 4)
        self.commit = "1"*40
        self.pins = controlled.Pins("2"*40, "3"*64, "4"*40, "5"*40, "6"*64)
        verified, self.payload = compose_requester_intent(self.run_id, self.actor, self.commit, self.intake)
        service = self.service = Mock()
        self.operator = controlled.ControlledIntake(
            service, policy.verify_hold, controlled.Requester(verified, None, None))
        # Compare serialization only, without admitting a run.
        prepared = controlled._prepare(self.payload, verified, self.pins)
        hold = self.hold = controlled._binding(prepared)
        expiry = datetime.now(UTC) + timedelta(minutes=3)
        approval = controlled.Approval(hold, "7"*64, self.pins.deployment_commit,
                                       self.pins.deployment_tree, expiry)
        identity = {key: getattr(hold, key) for key in (
            "run_id", "commit_sha", "repository", "evidence_ledger_id", "customer_id", "project_id")}
        service.load_capture_diagnostics_record.return_value = {"identity": {
            **identity, "report_language": prepared["report_language"],
            "assessment_depth": prepared["assessment_depth"],
        }}
        terminal = controlled._terminal_public_intake_payload(prepared)
        terminal["_controlled_v2"] = {**asdict(approval), "expires_at": expiry.isoformat()}
        terminal["_v2_start"] = dict(scope=controlled.start_scope(approval), grant_id="a"*64,
                                     qualification_receipt="b"*64, expires_at=expiry.isoformat())
        self.row = dict(status="accepted", attempt_count=1, payload=terminal,
                        request_sha256=hold.request_sha256, accepted_commit_sha=self.commit)
        service.load_public_intake.return_value = self.row
        service._store.load_public_intake = service.load_public_intake
        selected = policy.Adoption(
            run=RunBinding(**identity, snapshot_tree_sha=self.pins.tree_sha),
            git_store=None, report_store=None, owner="", declaration=b"", declaration_sha256="",
            inventory_sha256="", source_sha256=self.pins.source_sha256, intake_store=service._store,
            qualification_sha256=self.pins.qualification_sha256, decision_sha256=approval.decision_sha256,
            expires_at=expiry, evaluator_sha256="", deployed_commit_sha=self.pins.deployment_commit,
            deployed_tree_sha=self.pins.deployment_tree, request_sha256=hold.request_sha256)
        self.enterContext(patch.object(policy, "_ADOPTED", selected))

        def check_committed(value):
            if value is not selected or not policy._accepted(value):
                raise ValueError("uncommitted")

        self.check = self.enterContext(patch.object(policy, "current", side_effect=check_committed))
        self.receipt = self.enterContext(patch("nico.controlled_start_receipt_v2.require_committed_start"))
        self.enterContext(patch.object(routes, "_intake", side_effect=AssertionError("second intake")))
        self.enterContext(patch.object(routes, "dispatch_browser_continuation", side_effect=AssertionError))
        state = SimpleNamespace(comprehensive_api_controller=ComprehensiveApiController(service))
        self.request = Request({"type": "http", "app": SimpleNamespace(state=state)})

    def accept(self, intake=None):
        return accept_ordinary_request(self.request, run_id=self.run_id, authority=self.actor,
                                       source_commit=self.commit, intake=intake or self.intake)

    def test_read_only_retry_keeps_the_original_lifecycle(self):
        self.assertEqual(self.accept(), self.run_id)
        self.assertEqual(self.accept(), self.run_id)
        self.assertEqual(self.check.call_count, 2)
        self.assertEqual(self.receipt.call_count, 2)
        self.service.start.assert_not_called()
        self.service.reserve_public_intake.assert_not_called()
        self.service.load_read_only.assert_not_called()

    def test_missing_history_commitment_cannot_be_initialized_on_retry(self):
        self.service.load_capture_diagnostics_record.side_effect = ValueError("missing commitment")
        with self.assertRaises(OrdinaryIntakeDenied):
            self.accept()
        self.service.load_read_only.assert_not_called()

    def test_unverified_start_cannot_restore_browser_receipt(self):
        self.receipt.side_effect = ValueError("missing start decision")
        with self.assertRaises(OrdinaryIntakeDenied):
            self.accept()

    def test_compacted_reservation_and_canonical_scope_must_agree_with_intent(self):
        identity = self.service.load_capture_diagnostics_record.return_value["identity"]
        for target in (self.row["payload"], identity):
            for change in (dict(report_language="en"), dict(assessment_depth="other")):
                with patch.dict(target, change), self.assertRaises(OrdinaryIntakeDenied):
                    self.accept()

    def test_disabled_and_unrelated_intents_use_normal_intake(self):
        class NormalIntake(Exception):
            pass

        selected = policy._ADOPTED
        other = replace(selected, run=replace(selected.run, run_id="comprun_" + "5"*32))
        for release in (None, other):
            with patch.object(policy, "_ADOPTED", release), patch.object(
                    routes, "_intake", side_effect=NormalIntake) as admission:
                with self.assertRaises(NormalIntake):
                    self.accept()
                self.assertEqual(admission.call_args.args[1], self.payload)
        self.service.load_public_intake.assert_not_called()
        self.check.assert_not_called()

    def test_failure_or_missing_evidence_never_falls_back(self):
        for kind in ("held", "grant", "scope", "binding", "approval", "digest"):
            row = deepcopy(self.row)
            if kind == "held":
                row["status"] = "held"
            elif kind == "grant":
                del row["payload"]["_v2_start"]
            elif kind == "scope":
                row["payload"]["_v2_start"]["scope"] = "e"*64
            elif kind == "binding":
                row["payload"]["requester_binding"]["actor_id"] = 7
            elif kind == "approval":
                row["payload"]["_controlled_v2"]["decision_sha256"] = "c"*64
            else:
                row["request_sha256"] = "sha256:" + "8"*64
            self.service.load_public_intake.return_value = row
            with self.subTest(kind=kind), self.assertRaises(OrdinaryIntakeDenied):
                self.accept()

    def test_changed_intent_ledger_and_stale_adoption(self):
        for change in (dict(full_name="Other"), dict(locale="en"), dict(terms_shown="v2")):
            with self.assertRaises(OrdinaryIntakeDenied):
                self.accept(replace(self.intake, **change))
        identity = self.service.load_capture_diagnostics_record.return_value["identity"]
        with patch.dict(identity, evidence_ledger_id="other"), self.assertRaises(OrdinaryIntakeDenied):
            self.accept()
        self.check.side_effect = ValueError("expired")
        with self.assertRaises(OrdinaryIntakeDenied):
            self.accept()

    def test_private_reservation_and_requester_use_the_same_form(self):
        with patch.object(controlled.ControlledIntake, "reserve", return_value=self.hold) as reserve:
            self.assertEqual(self.operator.reserve_intent(self.intake, pins=self.pins), self.hold)
            expected = dict(self.payload)
            del expected["run_id"]
            reserve.assert_called_once_with(expected, pins=self.pins)
            with self.assertRaises(ComprehensiveRunConflict):
                self.operator.reserve_intent(replace(self.intake, terms_shown="other"), pins=self.pins)
