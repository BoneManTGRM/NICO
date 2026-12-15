from __future__ import annotations

from copy import deepcopy

import pytest

from nico.comprehensive_review_work_runtime_v1 import (
    _normalize_review_ledger,
    _review_action_record,
)


def test_zero_candidate_ledger_is_validator_compatible_but_persists_numeric() -> None:
    record = {
        "review_work_ledger": {
            "artifact_schema": "nico.comprehensive_review_work_ledger.v1",
            "candidate_count": 0,
            "candidate_ids": [],
        }
    }
    compatible = _review_action_record(record)
    assert compatible is not record
    assert compatible["review_work_ledger"]["candidate_count"] == "0"
    assert record["review_work_ledger"]["candidate_count"] == 0

    normalized = _normalize_review_ledger(dict(compatible["review_work_ledger"]))
    assert normalized["candidate_count"] == 0


def test_nonzero_review_ledger_is_unchanged() -> None:
    record = {"review_work_ledger": {"candidate_count": 3}}
    assert _review_action_record(record) is record


def test_bound_empty_review_keeps_its_audit_history_and_operator_digest() -> None:
    from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
    from nico.comprehensive_operator_approval_v1 import review_disclosure
    from nico.comprehensive_review_work_existing_app_v1 import _review_action_record as installed
    from nico.comprehensive_review_work_safe_v1 import apply_review_work_action, review_work_projection
    from tests.test_exception_first_reviewer_api_v1 import _record
    from tests.test_phase2_review_work_v1 import _human, _with_ledger

    record = _record(empty=True)
    ledger = apply_review_work_action(record, _human("start_session"))
    current = _with_ledger(record, ledger)
    before = deepcopy(current)
    assert ledger["audit_events"]
    for adapter in (_review_action_record, installed):
        projected = review_work_projection(adapter(current))["ledger"]
        assert type(projected["candidate_count"]) is int and projected["candidate_count"] == 0
        assert projected == ledger
    disclosure = review_disclosure(current)
    assert disclosure["review_work_ledger_sha256"] == canonical_sha256(ledger)
    assert disclosure["specialist_review_completed"] is False
    assert current == before and current["client_delivery_allowed"] is False

    for count in ("0", False, 0.0, None, 1):
        changed = _with_ledger(current, dict(ledger, candidate_count=count))
        with pytest.raises(ValueError, match="^review_work_ledger_candidate_count_mismatch$"):
            review_disclosure(changed)
