"""Exact prepared-pair evidence from the existing trusted Ordinary issuer.

This proof is server-owned and may be committed only with the two opaque
retained editions in their existing prepared-grant transaction. The caller
must already have the protected run row and requester authorization.
"""
from dataclasses import asdict, dataclass
import re

from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.generated_coverage_export_binding_v1 import _KEY
from nico.generated_coverage_pdf_boundary_v1 import (
    CoveragePageRange, CoveragePageRequest, _page_plan, verify_sealed_coverage_page,
)
from nico.generated_coverage_render_scope_v1 import _exact_profile
from nico.ordinary_committed_coverage_readback_v1 import committed_ordinary_coverage
from nico.ordinary_coverage_stage_commit_v1 import STAGE, STAGE_COMMIT_KEY
from nico.source_table_export_binding import _encoded
from nico.verified_complexity_view_v1 import _digest

_KEY_IN_GRANT = "ordinary_prepared_coverage_pair_v1"
_GRANT_PROOF_REQUIRED = "ordinary_prepared_coverage_required_v1"
_HASH = re.compile(r"[0-9a-f]{64}")
_LANG = ("en", "es-MX")


@dataclass(frozen=True, slots=True)
class OrdinaryPreparedCoverageProof:
    run_id: str
    revision: int
    integrity: str
    projection_digest: str
    source_ranges: tuple[CoveragePageRange, ...]
    final_ranges: tuple[CoveragePageRange, ...]

    def payload(self):
        return {
            "schema": _KEY_IN_GRANT,
            "run_id": self.run_id, "revision": self.revision, "integrity": self.integrity,
            "projection_digest": self.projection_digest,
            "source_ranges": [asdict(row) for row in self.source_ranges],
            "final_ranges": [asdict(row) for row in self.final_ranges],
        }


def _require(condition):
    if not condition:
        raise ValueError("ordinary_prepared_coverage_pair_mismatch")


def _hash(value):
    return type(value) is str and _HASH.fullmatch(value) is not None and bool(value.strip("0"))


@dataclass(frozen=True, slots=True)
class ProtectedCoverage:
    request: CoveragePageRequest
    primary: CoveragePageRange
    digest: str

    def for_locale(self, locale):
        return CoveragePageRequest(self.request.generated_export, self.request.original_profile, locale)


def protected_coverage(record):
    """Resolve the obligation before inspecting the grant, even if both fields vanished."""
    if not ordinary_coverage_proof_required(record):
        return None
    root = record["identity"]
    stages = record["stage_results"]
    final = stages[FINAL_REPORT_STAGE_ID]
    package = final["report_package"]
    tree = stages["immutable_repository_snapshot"]["snapshot"]["tree_sha"]
    scope = RunBinding(root["repository"], root["run_id"], root["commit_sha"], tree,
                       root["evidence_ledger_id"], root["customer_id"], root["project_id"])
    projection = committed_ordinary_coverage(record, trusted_scope=scope)
    _require(projection is not None and _encoded(projection.payload()) == _encoded(package["json"][_KEY]))
    execution = final["stage_execution"]
    key = "ordinary_verified_final_coverage_v1"
    primary = execution[key]
    _require(type(primary) is dict and set(primary) == {
        "schema", "source_run_id", "source_commit_sha", "committed_final_revision",
        "measurement_projection_sha256", "publication_lease_id", "locale", "first_page", "page_count",
        "projection_page_sha256", "source_pdf_sha256", "canonical_truth_sha256",
    })
    profile = _exact_profile(package["json"], projection.payload()).profile
    digest = _digest(projection.payload())
    locale = root["report_language"]
    request = CoveragePageRequest(projection, profile, locale)
    marker, _, _ = _page_plan(request)
    page = primary["first_page"]
    pages = package["pdf_page_count"]
    # The final report is published before cross-format verification, review
    # request and acceptance. Those transitions advance the run revision without
    # changing the source. The grant below pins the exact terminal revision.
    completed = record["completed_stages"]
    later = len(completed) - 1 - completed.index(FINAL_REPORT_STAGE_ID)
    stage_revision = stages[STAGE][STAGE_COMMIT_KEY]["committed_stage_revision"]
    _require(final["status"] == "complete" and locale in _LANG
             and all(final[field] == root[field] for field in
                     ("run_id", "repository", "commit_sha", "evidence_ledger_id", "report_language"))
             and execution.get("publication_phase") == "published"
             and primary.get("schema") == key
             and type(primary.get("publication_lease_id")) is str
             and re.fullmatch(r"frpub_[0-9a-f]{32}", primary["publication_lease_id"])
             and primary["publication_lease_id"] == execution["publication_lease_id"]
             and type(primary["committed_final_revision"]) is int
             and stage_revision < primary["committed_final_revision"] <= record["revision"] - later
             and primary["source_run_id"] == root["run_id"] and primary["source_commit_sha"] == root["commit_sha"]
             and primary["measurement_projection_sha256"] == digest
             and primary["locale"] == package["json"]["report_language"] == locale
             and _hash(primary["source_pdf_sha256"]) and primary["source_pdf_sha256"] == package["pdf_sha256"]
             and _hash(primary["canonical_truth_sha256"])
             and primary["canonical_truth_sha256"] == package["canonical_truth_sha256"]
             and type(page) is int and type(pages) is int and 2 <= page <= pages
             and type(primary["page_count"]) is int and primary["page_count"] == 1
             and primary["projection_page_sha256"] == marker
             and _hash(record.get("integrity_sha256"))
             and type(record.get("revision")) is int and record["revision"] > 0)
    return ProtectedCoverage(request, CoveragePageRange(locale, marker, page, 1, package["pdf_sha256"]), digest)


def build_ordinary_prepared_coverage_proof(record, coverage, alternate, retained):
    """Use only the published source and the existing localized render's receipt."""
    sources = {row.locale: row for row in (coverage.primary, alternate)}
    editions = {edition.locale: edition for edition in retained}
    _require(set(sources) == set(editions) == set(_LANG) and len(retained) == 2)
    finalized = []
    for locale in _LANG:
        row, edition = sources[locale], editions[locale]
        _require(row.artifact_sha256 == edition.source_pdf_sha256)
        finalized.append(verify_sealed_coverage_page(
            edition.content, seal=edition.binding, request=coverage.for_locale(locale), composed_range=row,
        ))
    return OrdinaryPreparedCoverageProof(
        record["identity"]["run_id"], record["revision"], record["integrity_sha256"],
        coverage.digest, tuple(sources[locale] for locale in _LANG), tuple(finalized),
    )


def verified_grant_pages(stored, run, coverage, sources, seals):
    """Match all fields to protected evidence, both source hashes and both final seals."""
    _require(type(stored) is dict and type(stored.get("source_ranges")) is list
             and len(stored["source_ranges"]) == len(_LANG))
    originals, finals, pages = [], [], {}
    for locale, row in zip(_LANG, stored["source_ranges"], strict=True):
        _require(type(row) is dict and type(row.get("first_page")) is int and row["first_page"] >= 2)
        request = coverage.for_locale(locale)
        marker, _, _ = _page_plan(request)
        original = CoveragePageRange(locale, marker, row["first_page"], 1, sources[locale])
        if locale == coverage.primary.locale:
            _require(original == coverage.primary)
        # The issuer prepends exactly one certificate to the finalized source.
        final = CoveragePageRange(locale, marker, original.first_page + 1, 1, seals[locale]["sha256"])
        originals.append(original)
        finals.append(final)
        pages[locale] = (request, final)
    proof = OrdinaryPreparedCoverageProof(run.run_id, run.revision, run.integrity, coverage.digest,
                                          tuple(originals), tuple(finals))
    _require(_encoded(stored) == _encoded(proof.payload()))
    return pages


def ordinary_coverage_proof_required(record):
    """Protected successful stage or final producer marker enables the strict route."""
    stages = record.get("stage_results")
    if type(stages) is not dict:
        return False
    earlier = stages.get(STAGE)
    final = stages.get(FINAL_REPORT_STAGE_ID)
    if type(earlier) is dict and STAGE_COMMIT_KEY in earlier:
        return True
    if type(final) is not dict:
        return False
    execution = final.get("stage_execution")
    if type(execution) is dict and "ordinary_verified_final_coverage_v1" in execution:
        return True
    for package in (final.get("report_package"), final.get("reports"), record.get("reports")):
        if isinstance(package, dict) and isinstance(package.get("json"), dict) and _KEY in package["json"]:
            return True
    return False
