"""Collector-only lease adapter for Ordinary owned source evidence.

Any callback must stage this compact value privately. Only the coordinator
may publish it after the existing exact worker claim wins its publication CAS.
Do not reconstruct a callback result from cached JSON or request state.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from inspect import Parameter, signature
import time

from nico.canonical_complexity_union_v1 import (
    AuthoritativeSourceInventory, reconcile_authorized_complexity,
)
from nico.exact_source_python_measurement_v1 import (
    AuthorizedPythonInput, RunBinding, measure_authorized_python,
)
from nico.generated_coverage_export_binding_v1 import (
    GeneratedCoverageExport, capture_generated_coverage,
)
from nico.ordinary_requester_capture_lease_v1 import (
    STAGE, OrdinaryCaptureLease, verified_capture_binding,
)
from nico.stage_production_measurement_join_v1 import assemble_production_measurements


@dataclass(frozen=True, slots=True)
class StageCoverageMeasurement:
    binding: RunBinding
    snapshot_id: str
    ticket_id: str
    tenant_claim_revision: int
    tenant_claim_integrity: str
    numerator: int
    denominator: int
    meets_99_percent: bool
    meets_100_percent: bool
    union_sha256: str
    python_batch_sha256: str
    gap_counts: tuple[tuple[str, str, int], ...]
    projection: GeneratedCoverageExport

    def __reduce_ex__(self, protocol):
        raise TypeError("stage_coverage_measurement_not_serializable")


@dataclass(frozen=True, slots=True)
class OrdinaryCoverageCall:
    lease: OrdinaryCaptureLease
    worker_ticket_id: str
    canonical_claim: Mapping
    existing_deadline: float
    record: Callable[[StageCoverageMeasurement], None]
    allow_local_overflow: bool = False

    def __reduce_ex__(self, protocol):
        raise TypeError("ordinary_coverage_call_not_serializable")


def supports_analyzed_input_observer(analyzer):
    """Don't change an existing analyzer behind a legacy or opaque wrapper."""
    try:
        observer = signature(analyzer, follow_wrapped=False).parameters.get("record_analyzed_input")
    except (TypeError, ValueError):
        return False
    return observer is not None and observer.kind in (
        Parameter.KEYWORD_ONLY, Parameter.POSITIONAL_OR_KEYWORD,
    )


def still_owns_stage(call):
    from nico.ordinary_requester_capture_lease_v1 import current_ordinary_capture_claim

    active = current_ordinary_capture_claim()
    return (type(call) is OrdinaryCoverageCall and active is not None
            and active.lease is call.lease and active.canonical_claim is call.canonical_claim
            and active.worker_ticket_id == call.worker_ticket_id
            and active.existing_deadline == call.existing_deadline)


def admitted_binding(call, *, context, snapshot, client):
    if not still_owns_stage(call) or not callable(call.record):
        return None
    binding = verified_capture_binding(
        call.lease, worker_ticket_id=call.worker_ticket_id,
        canonical_claim=call.canonical_claim, acquired_snapshot=snapshot,
        client=client, now_monotonic=time.monotonic(), existing_deadline=call.existing_deadline,
    )
    if binding is None or any(context.get(field) != getattr(binding, field) for field in
                              ("run_id", "repository", "customer_id", "project_id")):
        return None
    context_ledger = context.get("evidence_ledger_id")
    return binding if context_ledger in (None, binding.evidence_ledger_id) else None


def build_stage_measurement(call, python_input, *, files, measured, coverage, observed_inputs):
    if (not still_owns_stage(call) or type(python_input) is not AuthorizedPythonInput
            or python_input.binding != call.lease.binding or time.monotonic() >= call.existing_deadline
            or type(measured) is not dict
            or measured.get("analyzer_version") != "nico.typescript_ast_complexity.v1"):
        return None
    try:
        authority = AuthoritativeSourceInventory(python_input.binding, python_input.observed_supported_tree)
        production = assemble_production_measurements(
            authority, stage_id=STAGE, source_texts=files, measured=measured,
            profile=coverage, observed_inputs=observed_inputs,
        )
        python = measure_authorized_python(python_input, deadline=call.existing_deadline)
        if not python.accepted or time.monotonic() >= call.existing_deadline:
            return None
        union = reconcile_authorized_complexity(authority, production, python, profile=coverage)
        projection = capture_generated_coverage(
            union.projection, identity=asdict(authority.binding), stage_id=STAGE, profile=coverage,
        )
        if projection is None or not still_owns_stage(call):
            return None
        return StageCoverageMeasurement(
            authority.binding, call.lease.snapshot_id, call.worker_ticket_id,
            call.lease.revision, call.lease.integrity, union.files_measured, union.observed_supported_files,
            union.meets_99_percent, union.meets_100_percent, union.union_sha256,
            python.batch_sha256, union.gap_counts, projection,
        )
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None
