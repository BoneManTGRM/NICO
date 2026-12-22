"""Release-owned Architecture policy and its application to a protected run.

The release pins the approval bytes. That decision commits to the rubric,
the scoring implementation and the independent adjudicator's record. Only
references to this chain cross into the run. Nothing in a repository, request
or retained assessment can install a policy or supply executable code.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
import hashlib
import inspect
import json
from pathlib import Path
import re
import sys
from types import CodeType
import unicodedata

from nico.ordinary_architecture_receipt import (
    EVALUATOR_INPUT, PREVIOUS_INPUT, SUPPLEMENTED, VERSION as RECEIPT, evaluation_input, valid_receipt,
)
from nico.source_architecture_evidence_v1 import VERSION as OBSERVATION, verified_observation

APPROVAL = "nico.architecture-approval.v2"
CALIBRATION = "nico.architecture-calibration.v2"
HOLDOUT = "nico.architecture-holdout-result.v2"
SUPPORT = "nico.architecture-support.v1"
APPLICATION = "nico.architecture-application.v1"
_REPOSITORY = "BoneManTGRM/NICO"
# The earlier decision committed to the result through the calibration
# document. It cannot establish a pre-evaluation freeze for a new grade.
_RETIRED_APPROVAL = "nico.architecture-approval.v1"
_RETIRED_CALIBRATION = "nico.architecture-calibration.v1"
_RETIRED_HOLDOUT = "nico.architecture-holdout-result.v1"
_RETIRED_RECEIPT = "nico.ordinary-architecture-receipt.v2"


@dataclass(frozen=True, slots=True, repr=False)
class IntakeAuthentication:
    """Independent release-owner inputs. Never derive these from the packet.

    The private study and approval must be authenticated together by the
    release owner. These commitments alone confer no trust or run authority.
    """

    author: str
    adjudicator: str
    approved_by: str
    reviewers: tuple[str, ...]
    rubric_sha256: str
    calibration_sha256: str
    holdout_result_sha256: str
    evidence_sha256: str
    evidence: bytes
    study_sha256: str
    approval_sha256: str


@dataclass(frozen=True)
class PolicyRelease:
    """Embed the reviewed UTF-8 JSON documents and native evaluator in a code release."""

    approval_sha256: str
    approval: bytes
    rubric: bytes
    calibration: bytes
    holdout_result: bytes
    evaluate: Callable[[dict], int | None]
    authentication: IntakeAuthentication | None = None


# No independently approved release exists. Draft v0.1.0 is development material.
_RELEASE: PolicyRelease | None = None
# Independent static origin records are evidence, not evaluator code or
# approval. Key by exact (repository, commit, tree). Retain both the
# separately authenticated digest and canonical bytes for protected replay.
# Never populate this trust set from a request, assessed checkout or run.
_TRUSTED_ORIGINS: dict[tuple[str, str, str], tuple[str, bytes]] = {}
# Keep superseded, still trusted versions with their original versioned
# evaluator modules for readback only. Never consult these for a new score.
_PROJECTION_ONLY: tuple[PolicyRelease, ...] = ()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _document(raw: bytes) -> dict:
    # Require an unambiguous representation, including for nested scope objects.
    value = json.loads(raw)
    if (type(raw) is not bytes or not isinstance(value, dict)
            or json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() != raw):
        raise ValueError("architecture_policy_encoding")
    return value


def _instant(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("architecture_policy_time")
    return timestamp


def _digest(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value) and value.strip("0"))


def _principal(name: str) -> str:
    # Catch trivial aliases. The release owner must still authenticate each person.
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _number(value: str) -> Decimal:
    # Exact comparisons at the precision specified by the adjudicator.
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        raise ValueError("architecture_policy_measurement")
    return Decimal(value)


def _threshold(name: str, rule: dict) -> Decimal:
    if (not name.strip() or not isinstance(rule, dict)
            or set(rule) != {"metric", "operator", "threshold"}
            or not isinstance(rule["metric"], str) or not rule["metric"].strip()
            or rule["operator"] not in ("<=", ">=", "==")):
        raise ValueError("invalid_holdout_criterion")
    return _number(rule["threshold"])


def _validate_cycle_criteria(criteria: dict, checks: dict) -> None:
    """Use one pre-reveal contract for this candidate and its release intake."""
    from nico import ordinary_architecture_evaluator_v1 as candidate

    # JSON comparison keeps booleans distinct from numeric weights.
    if (not isinstance(criteria, dict)
            or json.dumps(criteria.get("static_measurement"), sort_keys=True)
            != json.dumps(candidate.criteria(), sort_keys=True)):
        raise ValueError("unapproved_or_mismatched_rubric")

    _validate_review_protocol(criteria, checks)


def _validate_review_protocol(criteria: dict, checks: dict) -> None:
    # The bare preparation form supplies only the measurement. An author must
    # supply the sampling requirements before the custodian can freeze it.
    protocol = criteria.get("review_protocol")
    if not isinstance(protocol, dict):
        raise ValueError("unset_review_minimum")

    def count(value):
        return type(value) is int and value > 0

    def counts(values):
        return (isinstance(values, dict) and bool(values)
                and all(name.strip() and count(value) for name, value in values.items()))

    families = protocol.get("minimum_independent_families_per_split")
    support = protocol.get("minimum_support_by_check")
    strata = protocol.get("required_strata_and_minima")
    if (not (count(families) or counts(families) and families.keys() == {"calibration", "holdout"})
            or not counts(support) or support.keys() != checks.keys()
            or not isinstance(strata, dict) or not strata
            or any(not name.strip() or not (count(value) or counts(value)) for name, value in strata.items())):
        raise ValueError("unset_review_minimum")


def _supported(observed: object, minimum: int | dict) -> bool | None:
    """None is an incomplete or malformed count, False is measured shortfall."""
    if isinstance(minimum, dict):
        if type(observed) is not dict or observed.keys() != minimum.keys():
            return None
        # Do not let an early shortfall hide a later malformed cell.
        cells = [_supported(observed[key], value) for key, value in minimum.items()]
        return None if None in cells else all(cells)
    if type(observed) is not int or observed < 0:
        return None
    return observed >= minimum


def _verified_support(release: PolicyRelease, names: tuple[str, ...], protocol: dict) -> bool:
    auth = release.authentication
    if (type(auth) is not IntakeAuthentication or type(auth.reviewers) is not tuple
            or len(auth.reviewers) < 2 or names != (auth.author, auth.approved_by, auth.adjudicator)):
        return False
    people = (*names, *auth.reviewers)
    if (any(type(p) is not str or not p.isprintable() or not _principal(p) for p in people)
            or len({_principal(p) for p in people}) != len(people)):
        return False
    pins = (auth.rubric_sha256, auth.calibration_sha256, auth.holdout_result_sha256,
            auth.approval_sha256, auth.evidence_sha256)
    if (pins != tuple(map(_sha, (release.rubric, release.calibration, release.holdout_result,
                                 release.approval, auth.evidence)))
            or not _digest(auth.study_sha256) or auth.study_sha256 in pins):
        return False
    return _support_record(_document(auth.evidence), protocol, rubric=auth.rubric_sha256,
                           calibration=auth.calibration_sha256, holdout=auth.holdout_result_sha256,
                           reviewers=auth.reviewers) is True


def _support_record(record, protocol, *, rubric, calibration, holdout, reviewers) -> bool | None:
    """Apply the frozen minima before advancing to approval and again at release intake."""
    expected = {"version": SUPPORT, "rubric_sha256": rubric,
                "independent_calibration_sha256": calibration,
                "holdout_result_sha256": holdout, "reviewers": list(reviewers)}
    if (set(record) != {*expected, "cohorts"} or any(record[k] != v for k, v in expected.items())
            or not isinstance(record["cohorts"], dict) or set(record["cohorts"]) != {"calibration", "holdout"}):
        return None
    families = protocol["minimum_independent_families_per_split"]
    minima = {split: {"families": families[split] if isinstance(families, dict) else families,
                      "strata": protocol["required_strata_and_minima"],
                      "support": protocol["minimum_support_by_check"]}
              for split in ("calibration", "holdout")}
    return _supported(record["cohorts"], minima)


def _accepted_holdout(result: dict, calibration: dict, criteria: dict, common: dict, *, version: str) -> bool:
    return _holdout_outcome(result, calibration, criteria, common, version=version) is True


def _holdout_outcome(result, calibration, criteria, common, *, version) -> bool | None:
    """Only a complete measurement can pass or close an authenticated study."""
    if (set(result) != {*common, "version", "status", "adjudicator", "independent_calibration_sha256",
                        "evaluated_at", "checks"}
            or result["version"] != version or result["status"] not in ("accepted", "failed")
            or any(result[key] != value for key, value in common.items())
            or result["adjudicator"] != calibration["adjudicator"]):
        return None
    checks = result["checks"]
    if (not isinstance(criteria, dict) or not criteria or not isinstance(checks, dict)
            or checks.keys() != criteria.keys()):
        return None
    accepted = result["status"] == "accepted"
    for name, requirement in criteria.items():
        check = checks[name]
        if (not isinstance(check, dict) or set(check) != {"passed", "measured", "evidence_sha256"}
                or type(check["passed"]) is not bool or not _digest(check["evidence_sha256"])):
            return None
        measured = _number(check["measured"])
        threshold = _threshold(name, requirement)
        meets = {"<=": measured <= threshold, ">=": measured >= threshold,
                 "==": measured == threshold}[requirement["operator"]]
        if not check["passed"] or not meets:
            accepted = False
    return accepted


@dataclass(frozen=True)
class ApprovedRubric:
    pins: dict
    valid_from: datetime
    valid_until: datetime
    evaluate: Callable[[dict], int | None] | None
    receipt_version: str
    acceptance_sha256: str | None = None

    def active(self, when: datetime) -> bool:
        return self.valid_from <= when < self.valid_until


def _source_dependencies_sha256(*, complete: bool = False) -> str:
    """Pin eligibility, original-byte checks and optional source-readiness facts.

    Use only the fixed dependencies of the installed observer and projector.
    No dependency name or path is ever selected by an approval document.
    """
    from nico import architecture_reviewed_source_readiness_v1 as readiness
    from nico import full_assessment_complexity_evidence as suffixes
    from nico import full_source_archive_profile_v1 as profile
    from nico import node_scanner_applicability_v1 as qt
    from nico import ordinary_architecture_receipt as projector
    from nico import snapshot_execution_inputs as blobs
    from nico import source_architecture_evidence_v1 as observer

    if (observer.verified_observation is not verified_observation or projector.evaluation_input is not evaluation_input
            or projector.verified_observation is not verified_observation or projector.valid_receipt is not valid_receipt
            or observer.VERSION != OBSERVATION or projector.VERSION != RECEIPT
            or projector.EVALUATOR_INPUT != EVALUATOR_INPUT
            or observer.reviewed_readiness is not readiness or projector._eligible is not profile._eligible
            or observer.is_supported_qt_translation_bytes is not qt.is_supported_qt_translation_bytes
            or projector.is_supported_qt_translation_bytes is not qt.is_supported_qt_translation_bytes
            or projector.matches_tree is not blobs.matches_tree or projector.raw_input_record is not blobs.raw_input_record
            or projector.CPP_SOURCE_SUFFIXES != suffixes.CPP_SOURCE_SUFFIXES
            or profile.SOURCE_SUFFIXES != set(suffixes.SOURCE_SUFFIXES)
            or projector.SKIP_PARTS is not profile.SKIP_PARTS
            or profile.SKIP_PARTS != {".git", ".venv", "venv", "node_modules", ".next", "dist", "build",
                                     "vendor", "coverage", "coverage_html", "__pycache__"}):
        raise ValueError("architecture_source_dependencies")
    modules = {module.__name__: _sha(Path(inspect.getfile(module)).read_bytes())
               for module in (readiness, suffixes, profile, qt, blobs)}
    # Keep development worksheets reproducible. New scoring releases must
    # additionally bind path and fixture classification and overflow limits.
    if complete:
        root = Path(__file__).resolve().parent
        for name in ("canonical_complexity_union_v1", "exact_source_python_measurement_v1",
                     "anonymous_git_overflow_v1", "hosted_assessment"):
            modules[f"nico.{name}"] = _sha((root / f"{name}.py").read_bytes())
    version = "v2" if complete else "v1"
    manifest = {"version": f"nico.architecture-source-dependencies.{version}", "modules": modules}
    return _sha(json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def _verified_release(release: PolicyRelease | None) -> ApprovedRubric | None:
    """Verify the complete release chain before using its references."""
    if (not isinstance(release, PolicyRelease)
            or not any(release is trusted for trusted in (_RELEASE, *_PROJECTION_ONLY))):
        return None
    verified = _validate_package(release, current_inputs=release is _RELEASE)
    if verified is not None and release.authentication is not None:
        # A packet can be internally consistent without ever reaching the
        # committed approval phase. Resolve the separate release-owned proof
        # on readback too, without touching the live host or regrading.
        from nico.ordinary_architecture_custody_v1 import acceptance_time
        committed = acceptance_time(release, verified)
        if committed is None:
            return None
        verified = replace(verified, valid_from=committed)
    return verified


def valid_candidate(release: PolicyRelease) -> bool:
    """Offline current intake only. Never install, trust or invoke a candidate."""
    if type(release) is not PolicyRelease:
        return False
    policy = _validate_package(release, current_inputs=True)
    return policy is not None and policy.active(datetime.now(timezone.utc))


@lru_cache(maxsize=1)
def _module_code(source: bytes, filename: str) -> CodeType:
    # Cache only compilation of identical trusted module bytes. Never cache
    # acceptance, timestamps, document checks or the runtime function.
    return compile(source, filename, "exec", dont_inherit=True)


def _evaluator_identity(fn: Callable, *, current: bool) -> dict:
    """Only inspect a release-supplied function. No name in a document is imported."""
    if (not inspect.isfunction(fn) or not fn.__module__.startswith("nico.")
            or fn.__qualname__ != fn.__name__ or inspect.iscoroutinefunction(fn)
            or inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn)):
        raise ValueError("architecture_evaluator_entry_point")
    path = Path(inspect.getfile(fn)).resolve(strict=True)
    module = sys.modules.get(fn.__module__)
    if (module is None or getattr(module, fn.__name__, None) is not fn
            or fn.__globals__ is not vars(module) or Path(module.__file__).resolve(strict=True) != path
            or not path.is_relative_to(Path(__file__).resolve().parent) or path.suffix != ".py"):
        raise ValueError("architecture_evaluator_origin")
    source = path.read_bytes()
    if current:
        # A source hash alone can silently pin a different revision from an
        # already-loaded evaluator. Compare the native entry point without
        # executing the module, its defaults or the evaluator.
        code = fn.__code__
        if (code.co_argcount != 1 or code.co_kwonlyargcount or fn.__defaults__
                or code.co_flags & (inspect.CO_VARARGS | inspect.CO_VARKEYWORDS)
                or fn.__closure__ or code.co_name != fn.__name__):
            raise ValueError("architecture_evaluator_signature")
        compiled = _module_code(source, code.co_filename)
        functions = [item for item in compiled.co_consts
                     if isinstance(item, CodeType) and item.co_name == fn.__name__]
        if functions != [code]:
            raise ValueError("architecture_evaluator_source_mismatch")
    return {"evaluator": f"{fn.__module__}.{fn.__name__}", "evaluator_sha256": _sha(source)}


def _scope(version: str, observer: str, projector: str) -> dict:
    return {"control": "architecture_debt", "receipt_version": version,
            "observation_version": OBSERVATION,
            "evaluator_input_version": EVALUATOR_INPUT if version == RECEIPT else PREVIOUS_INPUT,
            "evidence": "static_source", "observer_sha256": observer, "projector_sha256": projector}


def candidate_pins(evaluate: Callable) -> dict:
    """Freeze inputs before adjudication. This operation grants no authority."""
    from nico import ordinary_architecture_evaluator_v1 as development

    scope = _scope(RECEIPT, _sha(Path(inspect.getfile(verified_observation)).read_bytes()),
                   _sha(Path(inspect.getfile(evaluation_input)).read_bytes()))
    scope["source_dependencies_sha256"] = _source_dependencies_sha256(complete=evaluate is not development.evaluate)
    # Preserve the development worksheet. A separate scoring policy must
    # commit to its repository in all four independently reviewed documents.
    if evaluate is not development.evaluate:
        scope["repository"] = _REPOSITORY
    return {**_evaluator_identity(evaluate, current=True), "scope": scope}


def _rubric_header(rubric: dict) -> bool:
    # Common to archival readback and new freezes. Author checks for
    # historical documents remain with their original principal checks.
    return (set(rubric) == {"version", "status", "author", "scope", "criteria", "holdout_criteria"}
            and rubric["status"] == "approved" and isinstance(rubric["criteria"], dict) and bool(rubric["criteria"])
            and isinstance(rubric["version"], str)
            and bool(re.fullmatch(r"v?(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", rubric["version"], re.ASCII))
            and rubric["version"].removeprefix("v") != "0.1.0")


def study_scoring_contract(evaluate: Callable) -> dict:
    """Check the loaded study scorer's declaration without invoking it."""
    from nico import architecture_policy_conformance_v1 as conformance
    from nico import architecture_reviewed_source_readiness_v1 as readiness
    from nico import ordinary_architecture_boundary_v1 as boundary
    from nico import ordinary_architecture_evaluator_v1 as development
    from nico import ordinary_internal_architecture_review_v1 as internal

    evidence_only = (development.VERSION, readiness.VERSION, boundary.VERSION, boundary.RULE,
                     internal.VERSION, conformance.VERSION, "nico.ordinary-architecture-evidence.v1")
    if evaluate is development.evaluate:
        raise ValueError("bounded_static_measurement_only")
    module = sys.modules.get(getattr(evaluate, "__module__", None))
    declared = vars(module) if module is not None else {}
    measurement = declared.get("CRITERIA")
    version = declared.get("VERSION")
    if (not isinstance(version, str) or not version.strip() or version in evidence_only
            or not isinstance(measurement, dict) or measurement.get("control") != "architecture_debt"
            or measurement.get("measurement") != version):
        raise ValueError("architecture_scoring_contract_mismatch")
    return measurement


def freeze_rubric(raw: bytes, *, evaluate: Callable) -> dict:
    """Return common commitments for an independently pinned pre-reveal rubric.

    No approvals, thresholds, observations or evaluator outputs are generated.
    The custodian must compare the rubric digest to the author's authenticated
    decision and retain the entire return value before disclosing predictions.
    """
    from nico import ordinary_architecture_evaluator_v1 as development

    rubric = _document(raw)
    pins = candidate_pins(evaluate)
    checks = rubric.get("holdout_criteria")
    if (not _rubric_header(rubric) or rubric["scope"] != pins["scope"]
            or not isinstance(rubric["author"], str) or not _principal(rubric["author"])
            or not rubric["author"].isprintable() or not isinstance(checks, dict) or not checks):
        raise ValueError("unapproved_or_mismatched_rubric")
    for name, rule in checks.items():
        _threshold(name, rule)
    criteria = rubric["criteria"]
    if evaluate is development.evaluate:
        _validate_cycle_criteria(criteria, checks)
    else:
        measurement = study_scoring_contract(evaluate)
        if (json.dumps(criteria.get("static_measurement"), sort_keys=True, allow_nan=False)
                != json.dumps(measurement, sort_keys=True, allow_nan=False)):
            raise ValueError("architecture_scoring_contract_mismatch")
        _validate_review_protocol(criteria, checks)
    return {"rubric_version": rubric["version"], "rubric_sha256": _sha(raw), **pins}


def read_candidate(directory: Path, *, evaluate: Callable, approval_sha256: str,
                   authentication: IntakeAuthentication | None = None) -> PolicyRelease:
    """Offline intake only. The caller supplies the native function and independent decision pin."""
    if not _digest(approval_sha256):
        raise ValueError("architecture_approval_pin_required")

    def document(name: str) -> bytes:
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"architecture_document_missing:{name}")
        raw = path.read_bytes()
        try:
            _document(raw)
        except (ValueError, RecursionError, OverflowError) as error:
            raise ValueError(f"architecture_document_not_canonical:{name}") from error
        return raw

    decision = document("approval.json")
    if _sha(decision) != approval_sha256:
        raise ValueError("architecture_approval_pin_mismatch")
    candidate = PolicyRelease(approval_sha256=approval_sha256, approval=decision,
                              rubric=document("rubric.json"), calibration=document("calibration.json"),
                              holdout_result=document("holdout_result.json"), evaluate=evaluate,
                              authentication=authentication)
    expected = candidate_pins(evaluate)
    for name, raw in (("rubric", candidate.rubric), ("calibration", candidate.calibration),
                      ("holdout_result", candidate.holdout_result), ("approval", decision)):
        fields = _document(raw)
        if fields.get("scope") != expected["scope"]:
            raise ValueError(f"architecture_scope_mismatch:{name}")
        if name != "rubric" and any(fields.get(key) != expected[key] for key in ("evaluator", "evaluator_sha256")):
            raise ValueError(f"architecture_evaluator_mismatch:{name}")
    if not valid_candidate(candidate):
        raise ValueError("architecture_approval_package_mismatch")
    return candidate


def _retired_chain(calibration, result, rubric, decision, common, result_pin):
    """Read only the former v1 document layout from the protected release archive."""
    if (set(calibration) != {*common, "version", "status", "adjudicator", "independently_adjudicated",
                             "holdout_frozen", "holdout_disjoint", "calibration_set_sha256",
                             "holdout_sha256", "holdout_result_sha256"}
            or calibration["version"] != _RETIRED_CALIBRATION or calibration["holdout_result_sha256"] != result_pin
            or set(result) != {*common, "version", "status", "adjudicator", "calibration_set_sha256",
                               "holdout_sha256", "checks"}
            or result["version"] != _RETIRED_HOLDOUT or result["status"] != "accepted"
            or any(result[key] != value for key, value in common.items())
            or any(result[key] != calibration[key] for key in
                   ("adjudicator", "calibration_set_sha256", "holdout_sha256"))
            or rubric["author"].strip().casefold() in
                {decision["approved_by"].strip().casefold(), calibration["adjudicator"].strip().casefold()}):
        return False
    criteria, checks = rubric["holdout_criteria"], result["checks"]
    return (isinstance(criteria, dict) and bool(criteria) and isinstance(checks, dict)
            and checks.keys() == criteria.keys()
            and all(name.strip() and isinstance(rule, str) and rule.strip()
                    and isinstance(checks[name], dict) and set(checks[name]) == {"passed", "evidence_sha256"}
                    and checks[name]["passed"] is True and _digest(checks[name]["evidence_sha256"])
                    for name, rule in criteria.items()))


def _validate_package(release: PolicyRelease, *, current_inputs: bool) -> ApprovedRubric | None:
    try:
        if not _digest(release.approval_sha256) or _sha(release.approval) != release.approval_sha256:
            return None
        decision = _document(release.approval)
        rubric = _document(release.rubric)
        calibration = _document(release.calibration)
        result = _document(release.holdout_result)
        version = rubric["version"]
        retired = decision["version"] == _RETIRED_APPROVAL
        if retired and (current_inputs or not any(release is item for item in _PROJECTION_ONLY)):
            return None
        receipt_version = _RETIRED_RECEIPT if retired else RECEIPT
        if not current_inputs and not retired and rubric["scope"]["receipt_version"] == SUPPLEMENTED:
            receipt_version = SUPPLEMENTED
        if (decision["version"] not in (APPROVAL, _RETIRED_APPROVAL) or decision["status"] != "approved"
                or not _rubric_header(rubric) or calibration["status"] != "accepted"
                or calibration["independently_adjudicated"] is not True
                or calibration["holdout_frozen"] is not True or calibration["holdout_disjoint"] is not True
                or decision["independent_calibration_sha256"] != _sha(release.calibration)):
            return None
        start, end = _instant(decision["valid_from"]), _instant(decision["valid_until"])
        names = (rubric["author"], decision["approved_by"], calibration["adjudicator"])
        if start >= end or not all(isinstance(p, str) and p.strip() for p in names):
            return None
        result_pin = _sha(release.holdout_result)
        evidence = [calibration["calibration_set_sha256"], calibration["holdout_sha256"]]
        if retired:
            evidence.append(result_pin)
        else:
            evidence.extend([calibration["split_evidence_sha256"], calibration["adjudication_sha256"]])
        if len(set(evidence)) != len(evidence) or not all(_digest(pin) for pin in evidence):
            return None
        if current_inputs:
            from nico import ordinary_architecture_evaluator_v1 as candidate

            common = freeze_rubric(release.rubric, evaluate=release.evaluate)
            if release.evaluate is not candidate.evaluate and release.authentication is None:
                return None
        else:
            # Archived decisions retain the observed and projected source pins
            # from their own release. Never evaluate against today's source.
            observer, projector = rubric["scope"]["observer_sha256"], rubric["scope"]["projector_sha256"]
            if not _digest(observer) or not _digest(projector):
                return None
            scope = _scope(receipt_version, observer, projector)
            if not retired:
                dependencies = rubric["scope"].get("source_dependencies_sha256")
                if not _digest(dependencies):
                    return None
                scope["source_dependencies_sha256"] = dependencies
                if receipt_version == RECEIPT and "repository" in rubric["scope"]:
                    scope["repository"] = _REPOSITORY
            common = {"rubric_version": version, "rubric_sha256": _sha(release.rubric),
                      **_evaluator_identity(release.evaluate, current=False), "scope": scope}
        fields = {*common, "version", "status", "approved_by", "valid_from", "valid_until",
                  "independent_calibration_sha256"}
        if not retired:
            fields.add("holdout_result_sha256")
        if (set(decision) != fields or rubric["scope"] != common["scope"]
                or any(record[key] != value for record in (decision, calibration) for key, value in common.items())):
            return None
        if retired:
            if not _retired_chain(calibration, result, rubric, decision, common, result_pin):
                return None
        else:
            principals = {_principal(p) for p in names}
            if (calibration["version"] != CALIBRATION
                    or set(calibration) != {*common, "version", "status", "adjudicator", "independently_adjudicated",
                                             "holdout_frozen", "holdout_disjoint", "calibration_set_sha256",
                                             "holdout_sha256", "frozen_at", "split_evidence_sha256",
                                             "adjudication_sha256"}
                    or "" in principals or len(principals) != 3
                    or not _instant(calibration["frozen_at"]) < _instant(result["evaluated_at"]) <= start
                    or result["independent_calibration_sha256"] != decision["independent_calibration_sha256"]
                    or decision["holdout_result_sha256"] != result_pin
                    or not _accepted_holdout(result, calibration, rubric["holdout_criteria"], common, version=HOLDOUT)):
                return None
        pins = {"rubric_version": version, "rubric_sha256": common["rubric_sha256"],
                "evaluator_sha256": common["evaluator_sha256"], "approval_sha256": release.approval_sha256,
                "holdout_result_sha256": result_pin,
                "independent_calibration_sha256": decision["independent_calibration_sha256"]}
        acceptance_pin = None
        if release.authentication is not None:
            # Reproduce the original acceptance from the release commitments
            # even after archival. No live authority read during projection.
            from nico.ordinary_architecture_decision import acceptance

            if not current_inputs:
                _validate_review_protocol(rubric["criteria"], rubric["holdout_criteria"])
            if not _verified_support(release, names, rubric["criteria"]["review_protocol"]):
                return None
            acceptance_pin = acceptance(release)
            if not _digest(acceptance_pin):
                return None
        return ApprovedRubric(pins, start, end, release.evaluate if current_inputs else None,
                              receipt_version, acceptance_pin)
    except (AttributeError, ImportError, KeyError, OSError, TypeError, ValueError, OverflowError, RecursionError,
            SyntaxError, RuntimeError):
        return None


def projection_approval(pin: str) -> ApprovedRubric | None:
    """Resolve a retained decision only within the release-owned trust set."""
    for release in (_RELEASE, *_PROJECTION_ONLY):
        if isinstance(release, PolicyRelease) and release.approval_sha256 == pin:
            return _verified_release(release)
    return None


def _application(policy: ApprovedRubric, receipt: dict, ledger_id: str, when: datetime) -> dict:
    application = {"version": APPLICATION, **policy.pins, "applied_at": when.isoformat(),
                   "identity": dict(receipt["identity"]), "evidence_ledger_id": ledger_id,
                   "receipt_sha256": receipt["digest"], "scope_sha256": receipt["facts"]["scope_sha256"]}
    if policy.acceptance_sha256 is not None:
        application["acceptance_sha256"] = policy.acceptance_sha256
    return application


def _run_scope(receipt: dict, ledger_id: str) -> bool:
    from nico.repository_snapshot import repository_snapshot_id
    from nico.self_serve_candidate.run_identity import is_canonical_run_id

    identity = receipt["identity"]
    run_id = identity["run_id"]
    repository = identity["repository"]
    return (repository.isascii() and repository.lower() == _REPOSITORY.lower()
            and is_canonical_run_id(run_id) and identity["snapshot_id"] == repository_snapshot_id(run_id, repository)
            and ledger_id == "ledger_comprehensive_" + run_id.removeprefix("comprun_"))


def _new_score_scope(release: PolicyRelease | None, policy: ApprovedRubric, receipt: dict, ledger_id: str,
                     *, report=None) -> bool:
    from nico import ordinary_architecture_evaluator_v1 as development

    if policy.evaluate is None or policy.evaluate is development.evaluate or not _run_scope(receipt, ledger_id):
        return False
    # Fresh capture, scoring and issuance need a live, authenticated run decision.
    # Retained readback verifies the original binding without reauthorizing it.
    try:
        from nico.ordinary_architecture_decision import current_decision

        if report is not None:
            # Include the verified policy deadline in the host's final DB
            # clock check alongside both sessions, the run grant and roster.
            report = replace(report, valid_until=policy.valid_until)
        return (type(release) is PolicyRelease and _RELEASE is release and release.evaluate is policy.evaluate
                and release.approval_sha256 == policy.pins["approval_sha256"]
                and current_decision(release, receipt, ledger_id, report=report) is True)
    except (AttributeError, ImportError, KeyError, OSError, TypeError, ValueError, OverflowError, RuntimeError):
        return False


def bind_approval(receipt: dict, ledger_id: str | None) -> dict | None:
    """Called only at fresh capture, before the source stage is committed."""
    release = _RELEASE
    policy = _verified_release(release)
    if (policy is None or not policy.active(datetime.now(timezone.utc))
            or not isinstance(ledger_id, str) or not ledger_id.strip()
            or not isinstance(receipt, dict) or not valid_receipt(receipt, receipt.get("identity")) or receipt["version"] != RECEIPT
            or receipt["status"] != "verified" or not receipt["facts"]["components"]
            or not _new_score_scope(release, policy, receipt, ledger_id)):
        return None
    # Authority resolution can block. Bind at completion, never backdate.
    now = datetime.now(timezone.utc)
    if not policy.active(now) or _RELEASE is not release:
        return None
    return _application(policy, receipt, ledger_id, now)


def matching_approval(receipt: dict, ledger_id: str, application: object, *, scoring: bool,
                      report=None) -> ApprovedRubric | None:
    """Call only after checking protected origin and receipt identity.

    New scores require a current decision. Historical projections verify its
    binding at capture and never run the evaluator or grant a new score.
    """
    if (report is not None and not scoring
            or not isinstance(receipt, dict) or not isinstance(application, dict)
            or not isinstance(ledger_id, str) or not ledger_id.strip()):
        return None
    release = _RELEASE
    policy = (_verified_release(release) if scoring
              else projection_approval(application.get("approval_sha256")))
    try:
        when = _instant(application["applied_at"])
        now = datetime.now(timezone.utc)
        if (policy is None or when > now or not policy.active(when) or (scoring and not policy.active(now))
                or receipt["version"] != policy.receipt_version or receipt["status"] != "verified"
                or not valid_receipt(receipt, receipt["identity"]) or not receipt["facts"]["components"]
                or (policy.acceptance_sha256 is not None and not _run_scope(receipt, ledger_id))
                or application != _application(policy, receipt, ledger_id, when)):
            return None
        if scoring and (not _new_score_scope(release, policy, receipt, ledger_id, report=report)
                        or not policy.active(datetime.now(timezone.utc)) or _RELEASE is not release):
            return None
        return policy
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
