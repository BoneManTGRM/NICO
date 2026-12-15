"""Local contract tests only. Never authorize a run or create an issued report."""
from copy import deepcopy
from unittest import TestCase

from nico import declared_python_policy_v1 as release
from nico import declared_python_measurement_v1 as measure
from nico import ordinary_delivery_scores as issuance
from nico import ordinary_first_party_policy_v1 as prior
from nico import ordinary_score_inputs as inputs
from nico import ordinary_architecture_approval as independent


def _abstention():
    """Exercise the actual no-receipt validators with no grades or grants."""
    blank = release._proof(None, None)
    arch = dict(id="architecture_debt", presented_score=None, exclude_from_maturity=True,
                score_input_provenance=blank)
    capacity = inputs.delivery_input({}, {}, arch, {})
    delivery = dict(id="velocity_complexity", presented_score=None, exclude_from_maturity=True,
                    score_input_provenance=capacity, score_contract={
                        "version": "nico.immutable-delivery-capacity.v1", "architecture_weight": 0.6,
                        "immutable_ci_weight": 0.4, "mutable_activity_affects_technical_score": False})
    sections = [arch, delivery] + [{"id": name} for name in sorted(inputs._CONTROLS - {
        arch["id"], delivery["id"]})]
    snapshot = dict(run_id="offline", repository="BoneManTGRM/NICO", commit_sha="unavailable")
    assessment = dict(snapshot, sections=sections)
    assessment[inputs.MARKER] = inputs.population_marker(assessment, snapshot)
    return {"immutable_repository_snapshot": {"snapshot": snapshot},
            "repository_and_delivery_evidence": {"repository_evidence": {}},
            "evidence_reconciliation_and_scoring": {"assessment": assessment}}


class ReleaseContract(TestCase):
    def test_absent_authority_and_request_fields(self):
        self.assertIsNone(release._QUALIFIED)
        self.assertIsNone(release._ADOPTED)
        self.assertIsNone(prior._ADOPTED)
        self.assertIsNotNone(release.evaluator_digest())
        self.assertEqual(release.VERSION, measure.VERSION)
        original = independent._RELEASE
        proposed = {"architecture_policy": release.VERSION, "adopted": True, "qualified": True}
        self.assertIsNone(release.scoring_input(proposed, proposed, None))
        score, proof = inputs.architecture_input(proposed, proposed)
        self.assertIsNone(score)
        self.assertEqual(proof, inputs._provenance(inputs.ARCHITECTURE, None, None,
                         ["architecture_receipt_untrusted", "architecture_calibration_missing"]))
        self.assertIs(independent._RELEASE, original)
        self.assertFalse(release.workflow_matches(proposed))
        with self.assertRaises(ValueError):
            release._qualified(None)

    def test_no_receipt_allows_draft_never_issuance(self):
        stages = _abstention()
        context = dict(prior_stage_results=stages, run_id="offline")
        original = deepcopy(context)
        canonical = {"stage_summaries": []}
        prior.attach(canonical, context)
        self.assertEqual(context, original)
        self.assertEqual(canonical, {"stage_summaries": []})
        with self.assertRaises(ValueError):
            release.report_record(context, report=object())
        with self.assertRaises(ValueError):
            issuance.require_current_delivery_approval(dict(stage_results=stages))

    def test_cross_track_and_missing_record_rejected(self):
        assessment = _abstention()["evidence_reconciliation_and_scoring"]["assessment"]
        self.assertTrue(inputs.valid_score_population(assessment))
        for index, update in (
            (0, dict(version=inputs.ARCHITECTURE)), (0, dict(accepted_score=0)),
            (0, dict(approval_sha256="1" * 64)), (1, dict(architecture_policy=None)),
            (1, dict(architecture_score=0)), (1, dict(version=inputs.LEGACY_DELIVERY)),
        ):
            copy = deepcopy(assessment)
            copy["sections"][index]["score_input_provenance"].update(update)
            copy[inputs.MARKER] = inputs.population_marker(copy, copy[inputs.MARKER])
            self.assertFalse(inputs.valid_score_population(copy), update)

    def test_denominator_and_delivery_proxy(self):
        self.assertEqual(inputs.capacity_score(0, 0), 0)
        self.assertEqual(inputs.capacity_score(0, 100), 40)
        self.assertEqual(inputs.capacity_score(100, 0), 60)
        self.assertIsNone(inputs.capacity_score(None, 100))
        self.assertIsNone(inputs.capacity_score(100, None))
        self.assertIsNone(inputs.capacity_score(True, 100))
        self.assertIsNone(inputs.capacity_score(100, False))
        for state in ("empty", "incomplete", "unavailable", "untrusted"):
            self.assertIsNone(inputs._replay_ci({"receipt_status": state}, {}, "")[0])
        _, rules = measure.scope._local_scan_scope()
        for changed in (rules[:-1], rules[::-1], [*rules, rules[0]],
                        [dict(rules[0], applicability="excluded", exceptions=["explicit_scope_exclusion"]), *rules[1:]],
                        [dict(rules[0], obligation="require"), *rules[1:]]):
            with self.assertRaises(ValueError):
                measure.population(changed)

    def test_empty_support_and_unbound_table_rejected(self):
        from hashlib import sha256
        from nico import declared_python_report_v1 as display

        empty = b"{}"
        self.assertEqual(display.VERSION, release.VERSION)
        with self.assertRaises(ValueError):
            release._qualified(release.Qualification(empty, sha256(empty).hexdigest(), empty, "0" * 64))
        with self.assertRaises(ValueError):
            prior.retained_rows({"stage_summaries": [dict(stage_id=prior._STAGE,
                              structured_tables=[{"title": display.TITLE, "rows": []}])]})
        with self.assertRaises(ValueError):
            prior.retained_rows({"assessment": {"sections": [
                dict(id="architecture_debt", score_input_provenance={
                    "version": release.VERSION, "declared_measurement": {"score": 100},
                })]}})
