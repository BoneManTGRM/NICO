"""Private detached-stage mailbox and canonical commit projection.

A worker may offer evidence, but only the existing canonical stage-result
compare-and-swap may commit the projection. Nothing here performs a write.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from hmac import compare_digest
import re
from threading import Lock
import time

from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport
from nico.ordinary_coverage_collector_v1 import StageCoverageMeasurement
from nico.ordinary_requester_capture_lease_v1 import (
    STAGE, OrdinaryCaptureLease, SpecialistCaptureLease, _exact_snapshot, _owns_claim,
    current_ordinary_capture_claim, live_capture_lease,
)
from nico.report_source_coverage_display_v1 import source_coverage_fraction, source_coverage_percentage
from nico.verified_complexity_view_v1 import _digest

STAGE_COMMIT_KEY = "ordinary_verified_coverage_commit_v1"
SPECIALIST_KEY = "ordinary_specialist_measurement_v1"
_SHA = re.compile(r"[0-9a-f]{64}")
_MAX = 20_000
_BINDING = ("run_id", "repository", "commit_sha", "snapshot_tree_sha",
            "evidence_ledger_id", "customer_id", "project_id")
_PY_GAPS = frozenset({"per_file_limit", "deadline_unexamined", "bytes_not_available",
                     "blob_integrity", "unresolved_lfs_pointer", "measurement_unavailable"})
_GAPS = {
    "ci_python": _PY_GAPS, "support_python": _PY_GAPS,
    "production": frozenset({"symlink_not_followed", "sampled_not_analyzed", "size_limit_recorded",
                             "unavailable_recorded", "unsampled_exact_reason_unverified"}),
    "non_code": frozenset({"qt_translation_xml"}),
    "unmeasured": frozenset({"symlink_not_followed", "qt_applicability_unverified", "outside_measured_scopes"}),
}


class _StageCoverageCommit:
    __slots__ = ("lease", "measurement", "deadline")

    def __init__(self, lease, measurement, deadline):
        self.deadline = deadline
        self.lease = lease
        self.measurement = measurement

    def __reduce_ex__(self, protocol):
        raise TypeError("ordinary_coverage_commit_not_serializable")


def _same_measurement(value, lease):
    return (type(value) is StageCoverageMeasurement and value.binding == lease.binding
            and value.snapshot_id == lease.snapshot_id and value.ticket_id == lease.ticket_id
            and type(value.tenant_claim_revision) is int and value.tenant_claim_revision == lease.revision
            and type(value.tenant_claim_integrity) is str
            and compare_digest(value.tenant_claim_integrity, lease.integrity))


class StageCoverageMailbox:
    """One ready callback, bound to one running claim; duplicate offers deny."""

    def __init__(self, lease: OrdinaryCaptureLease | SpecialistCaptureLease):
        self._lease = lease
        self._lock = Lock()
        self._closed = False
        self._offered = False
        self._value = None
        self._deadline = 0.0

    def _record(self, worker, measurement) -> None:
        with self._lock:
            if (self._closed or _MAILBOX.get() is not self
                    or current_ordinary_capture_claim() is not worker or worker.lease is not self._lease):
                return
            if self._offered or not _same_measurement(measurement, self._lease):
                self._offered = True
                self._value = None
                return
            self._offered = True
            self._value = measurement
            self._deadline = worker.existing_deadline

    def finish(self):
        with self._lock:
            self._closed = True
            item, self._value = self._value, None
            # A result may finish before its normal stage timeout but after
            # this claim's earlier orphan/acquisition cutoff.
            if time.monotonic() >= self._deadline:
                item = None
        return _StageCoverageCommit(self._lease, item, self._deadline) if item is not None else None

    def __reduce_ex__(self, protocol):
        raise TypeError("ordinary_coverage_mailbox_not_serializable")


_MAILBOX: ContextVar[StageCoverageMailbox | None] = ContextVar("nico_ordinary_coverage_mailbox", default=None)


@contextmanager
def scoped_stage_coverage_mailbox(mailbox: StageCoverageMailbox):
    worker = current_ordinary_capture_claim()
    token = _MAILBOX.set(mailbox if worker is not None and worker.lease is mailbox._lease else None)
    try:
        yield
    finally:
        _MAILBOX.reset(token)


def current_ordinary_coverage_recorder():
    worker, mailbox = current_ordinary_capture_claim(), _MAILBOX.get()
    if worker is None or mailbox is None or worker.lease is not mailbox._lease:
        return None

    def record(measurement: StageCoverageMeasurement) -> None:
        mailbox._record(worker, measurement)

    return record


def _valid_gaps(gaps, total):
    if type(gaps) is not tuple or len(gaps) > sum(map(len, _GAPS.values())):
        return False
    keys, remaining = set(), total
    for gap in gaps:
        if type(gap) is not tuple or len(gap) != 3:
            return False
        role, reason, count = gap
        if (type(role) is not str or type(reason) is not str or reason not in _GAPS.get(role, ())
                or (role, reason) in keys or type(count) is not int or not 0 < count <= remaining):
            return False
        keys.add((role, reason))
        remaining -= count
    return remaining == 0


def _valid_profile_gaps(profile, gaps, *, measured, observed):
    """Keep the persisted gap roles aligned with the original production inventory."""
    if not _valid_gaps(gaps, observed - measured):
        return False
    eligible = profile.get("eligible_source_files")
    excluded = profile.get("complexity_excluded_source_files")
    analyzed = profile.get("analyzed_source_files")
    if any(type(value) is not int for value in (eligible, excluded, analyzed)):
        return False
    return (0 <= analyzed <= eligible and 0 <= excluded
            and eligible + excluded == observed
            and analyzed + sum(count for role, _, count in gaps if role == "production") == eligible)


def _projection_matches(value, profile, profile_digest):
    binding = value.binding
    export = value.projection
    if (type(export) is not GeneratedCoverageExport
            or export.identity_values != tuple(getattr(binding, key) for key in _BINDING) + (STAGE, profile_digest)
            or type(export.rows) is not tuple or len(export.rows) != 7
            or any(type(row) is not tuple or len(row) != 2 or type(row[0]) is not str
                   or type(row[1]) not in (str, int, float) for row in export.rows)):
        return False
    alone = source_coverage_fraction(profile, "observed_source_files")
    alone_percent = source_coverage_percentage(profile, "observed_source_files", "whole_repository_coverage_percent")
    count, total = value.numerator, value.denominator
    expected = (
        ("Production files analyzed", profile["analyzed_source_files"]),
        ("Excluded from production scope", profile["complexity_excluded_source_files"]),
        ("Whole supported-source coverage (%)", round(100 * count / total, 2)),
        ("Observed supported-source coverage fraction", f"{count} / {total}"),
        ("Production alone over all supported source (%)", alone_percent),
        ("Production alone over all supported source", alone),
        ("Distinct files with verified complexity", count),
    )
    return type(alone_percent) in (int, float) and compare_digest(_digest(export.rows), _digest(expected))


def ordinary_coverage_commit_metadata(candidate, *, record, stage_id, result):
    """Call only inside canonical stage intake, before the existing exact CAS."""
    try:
        if (stage_id != STAGE or type(candidate) is not _StageCoverageCommit
                or not live_capture_lease(candidate.lease) or time.monotonic() >= candidate.deadline
                or result.get("status") != "complete"
                or result.get("human_review_required") is not True
                or result.get("client_delivery_allowed") is not False):
            return None
        value, lease = candidate.measurement, candidate.lease
        before = record["revision"]
        if (not _same_measurement(value, lease) or type(before) is not int or before != lease.revision
                or type(record["integrity_sha256"]) is not str
                or not compare_digest(record["integrity_sha256"], lease.integrity)
                or not _owns_claim(record, ticket_id=lease.ticket_id, binding=lease.binding)
                or not _exact_snapshot(record["stage_results"]["immutable_repository_snapshot"]["snapshot"],
                                       lease.binding, lease.snapshot_id)):
            return None
        repo, complexity = result["repository_evidence"], result["complexity_evidence"]
        tenant = ("run_id", "repository", "customer_id", "project_id")
        if (any(result.get(key) != getattr(value.binding, key)
                for key in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
                or repo.get("status") != "attached" or repo.get("required_source_evidence_complete") is not True
                or repo.get("provider_access_binding_consistent") is not True
                or repo.get("repository_provider") != "github" or repo.get("repository_provider_instance") != "github.com"
                or repo.get("provider_access_observed") is not True or repo.get("provider_access_mode") != "anonymous_public"
                or repo.get("provider_credential_used") is not False):
            return None
        for section in (repo, complexity):
            if (section.get("idempotent_reuse") is not False or section.get("snapshot_id") != value.snapshot_id
                    or section.get("snapshot_commit_sha") != value.binding.commit_sha
                    or section.get("snapshot_tree_sha") != value.binding.snapshot_tree_sha
                    or any(section.get(key) != getattr(value.binding, key) for key in tenant)):
                return None
        profile = complexity["profile_coverage"]
        total, count = value.denominator, value.numerator
        if (type(profile) is not dict or repo["file_evidence"]["profile_coverage"] != profile
                or profile.get("inventory_complete") is not True
                or profile.get("coverage_denominator_scope") != "complete_source_inventory"
                or type(profile.get("observed_source_files")) is not int
                or type(total) is not int or type(count) is not int or not 0 < count <= total <= _MAX
                or profile["observed_source_files"] != total
                or type(profile.get("analyzed_source_files")) is not int
                or not 0 <= profile["analyzed_source_files"] <= count
                or type(profile.get("complexity_excluded_source_files")) is not int
                or not 0 <= profile["complexity_excluded_source_files"] <= total
                or value.meets_99_percent is not (100 * count >= 99 * total)
                or value.meets_100_percent is not (count == total)
                or any(type(h) is not str or _SHA.fullmatch(h) is None
                       for h in (value.union_sha256, value.python_batch_sha256))
                or not _valid_profile_gaps(profile, value.gap_counts, measured=count, observed=total)):
            return None
        profile_digest = _digest(profile)
        if not _projection_matches(value, profile, profile_digest):
            return None
        # No paths, source text, report rows, credential, raw ticket, or lease
        # object are retained. The canonical record already binds stage/tenant.
        return {
            "schema": SPECIALIST_KEY if type(lease) is SpecialistCaptureLease else STAGE_COMMIT_KEY,
            "stage_id": STAGE,
            "snapshot_id": value.snapshot_id,
            "committed_stage_revision": before + 1,
            "parent_claim_revision": before,
            "parent_claim_integrity_sha256": lease.integrity,
            "parent_ticket_sha256": sha256(lease.ticket_id.encode("ascii")).hexdigest(),
            "profile_sha256": profile_digest,
            "union_sha256": value.union_sha256,
            "python_batch_sha256": value.python_batch_sha256,
            "projection_sha256": _digest(value.projection.payload()),
            "measured": count, "observed_supported": total,
            "gap_counts": [list(row) for row in sorted(value.gap_counts)],
            "meets_99_percent": value.meets_99_percent,
            "meets_100_percent": value.meets_100_percent,
        }
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        return None
