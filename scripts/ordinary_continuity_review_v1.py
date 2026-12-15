"""In-memory custodian entry point. No public route, discovery or scoring."""
from functools import partial
import json
from pathlib import Path

from nico import ordinary_continuity_report_v1 as report
from nico import ordinary_continuity_review_v1 as review
from nico import ordinary_continuity_witness_v1 as witness
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.ordinary_architecture_review_export import _check_window, _require
from nico.ordinary_requester_capture_lease_v1 import _anonymous
from nico.repository_snapshot import repository_snapshot_id
from scripts import ordinary_architecture_review as blind
from scripts import ordinary_continuity_source_v1 as source

_VERSION = "nico.ordinary-compatibility-review.v1"


def _pins(tree, *, git_dir=None):
    pins = blind._pins(tree, source=git_dir)
    capture = ("ordinary_architecture_boundary_v1", "ordinary_architecture_review_export", "ordinary_review_sessions_v1",
               "ordinary_direct_policy_v1", "ordinary_direct_imports_v1",
               "ordinary_review_outbox_v1", "ordinary_reviewer_callback_v1", "ordinary_architecture_custody_v1",
               "comprehensive_api_routes", "comprehensive_run_service",
               "comprehensive_run_store", "runtime_deployment_commit_resolution")
    files = (__file__, review.__file__, witness.__file__, source.__file__, report.__file__,
             *(blind._ROOT / "scripts" / (name + ".py") for name in (
                 "ordinary_reviewer_standing_reader_v1", "ordinary_reviewer_enrollment_v1",
                 "ordinary_reviewer_sessions_v1", "ordinary_reviewer_identity_v1",
                 "ordinary_reviewer_publisher_v1", "ordinary_reviewer_ingress_v1", "ordinary_reviewer_operator_v1",
                 "ordinary_reviewer_binding_v1", "ordinary_architecture_conformance_v1",
                 "ordinary_offline_source_preflight", "ordinary_conformance_display_v1",
                 "ordinary_conformance_screen_v1")),
             *(blind._ROOT / "nico" / (name + ".py") for name in capture))
    for filename in files:
        path = Path(filename).resolve()
        relative = str(path.relative_to(blind._ROOT))
        raw = path.read_bytes()
        _require(raw == blind._read_git(git_dir, "cat-file", "blob", f"{tree}:{relative}"))
        pins[relative] = blind._sha(raw)
    return pins


def _study(access, reservation, decisions, repo, *, rules=(), record=None, direct_policy=None):
    b = access.run
    # _authorized_read verifies this mount before the case read and after
    # projection. No worktree discovery or browser-selected Git directory.
    git_dir = blind._STUDY_SOURCE / "reviewer" / ".git" if rules else None
    pins = _pins(access.integrated_tree, git_dir=git_dir)
    case = {
        "case_id": blind.split_policy._identifier(access.case_id), "family_id": witness.REPOSITORY,
        "enrollment_sha256": access.enrollment_sha256, "entry_sha256": access.entry_sha256,
        "run_id": b.run_id, "repository": b.repository, "commit_sha": b.commit_sha,
        "tree_sha": b.snapshot_tree_sha, "snapshot_id": repository_snapshot_id(b.run_id, b.repository),
        "evidence_ledger_id": b.evidence_ledger_id, "revision": access.revision,
        "integrity_sha256": access.integrity, "request_sha256": access.request_sha256,
        "reservation_sha256": blind._sha(blind._encode(reservation)),
    }
    scope = {"version": _VERSION, "tree": access.integrated_tree, "pins": pins,
             "rule": review.RULE, "policy_sha256": source.POLICY_SHA256, "split": "excluded",
             "route": review.ROUTE, "role": "specialist_session", "pin_required": True}
    declared = ()
    if rules:
        metadata, declared = direct_policy
        _require(metadata["population_sha256"] == blind._sha(blind._encode(declared)))
        scope["direct_policy"] = {**metadata, "evaluator_sha256": pins["nico/ordinary_direct_imports_v1.py"]}
        # Commit the retained input identity without predicting, reading source
        # observations or putting a potentially descriptive case name on the sheet.
        receipt = record["stage_results"][review.STAGE]["repository_evidence"]["architecture_receipt"]
        _require(receipt["version"] == blind.projection.VERSION and blind.approval._digest(receipt["digest"]))
        case["case_id"] = blind._sha(blind._encode([case["enrollment_sha256"], case["case_id"]]))
        case["receipt_sha256"] = receipt["digest"]
        scope["boundary"] = {
            "version": blind.boundary.VERSION,
            "evaluator_sha256": pins["nico/ordinary_architecture_boundary_v1.py"],
            "receipt_version": receipt["version"],
            "input_version": blind.projection.EVALUATOR_INPUT,
            "population_sha256": blind._sha(blind._encode([
                item for rule in rules for item in blind.boundary.opportunities(rule)
            ])),
        }
    predicates = source.PREDICATES + review.PREDICATES + report.PREDICATES

    def opportunities(row):
        for name in predicates:
            item = {"case_id": row["case_id"], "case_sha256": blind._sha(blind._encode(row)),
                    "criterion": review.RULE, "predicate": name,
                    "kind": "source" if name in source.PREDICATES else "runtime",
                    "locations": source.LOCATIONS.get(name, [])}
            yield {**item, "opportunity_id": blind._sha(blind._encode([scope, item])),
                   "decision_sha256": None}

        for rule in rules:
            for descriptor in blind.boundary.opportunities(rule):
                item = {"case_id": row["case_id"], "case_sha256": blind._sha(blind._encode(row)),
                        "criterion": blind.boundary.VERSION, **descriptor}
                yield {**item, "opportunity_id": blind._sha(blind._encode([scope, item])),
                       "decision_sha256": None}

        # Use a separate descriptor field. A declaration cannot masquerade
        # as one of the eleven fixed source checks, even with the same ID.
        for descriptor in declared:
            item = {"case_id": row["case_id"], "case_sha256": blind._sha(blind._encode(row)),
                    "criterion": scope["direct_policy"]["version"], "direct_rule": descriptor}
            yield {**item, "opportunity_id": blind._sha(blind._encode([scope, item])),
                   "decision_sha256": None}

    inventory = {**scope, "excluded": blind._manifest([case], opportunities)}
    frozen = blind._encode(inventory)
    digest = blind._sha(frozen)
    blanks = list(opportunities(case))
    if decisions is None:
        # No source read, report replay or predicted status during the freeze.
        _require(repo is None and access.inventory_sha256 is None and access.decisions_sha256 is None)
    else:
        _require(digest == access.inventory_sha256 and access.decisions_sha256 is not None)
        _require(not decisions.is_symlink() and decisions.is_file()
                 and decisions.stat().st_size <= 128 * 1024
                 and not decisions.resolve().is_relative_to(blind._ROOT)
                 and (repo is None or not decisions.resolve().is_relative_to(repo.resolve())))
        if rules:
            from scripts.ordinary_reviewer_enrollment_v1 import _decision_bytes

            raw = _decision_bytes(decisions, repo)
            _require(blind._sha(raw) == access.decisions_sha256)
            blind._validate_decisions([case], json.loads(raw, object_pairs_hook=blind._unique), opportunities)
        else:
            blind._decision_commitment([case], decisions, access.decisions_sha256, opportunities)
        _check_window(access)
    return scope, case, predicates, blanks, frozen, digest


def _project(access, record, reservation, decisions, repo, *, rules=(), direct_policy=None):
    scope, case, predicates, blanks, frozen, digest = _study(
        access, reservation, decisions, repo, rules=rules, record=record, direct_policy=direct_policy,
    )
    if decisions is None:
        return {"inventory.json": frozen, "boundary.blind.json": blind._encode(blanks)}
    b = access.run
    runtime, receipt = review.observe(access, record, reservation)
    provenance = {}
    if receipt is not None:
        provenance = {"receipt_sha256": receipt["digest"],
                      "receipt_status": receipt["status"], "eligible": receipt["eligible"],
                      "observed": receipt["observed"], "unsupported": receipt["unsupported"],
                      "missing": receipt["missing"], "gaps": receipt["facts"]["gaps"],
                      "observation_sha256": receipt["facts"]["observation_sha256"],
                      "inventory_sha256": receipt["facts"]["imports"]["inventory_sha256"]}
    if repo is not None and provenance:
        static = source.observe_source(repo, b, provenance["inventory_sha256"])
    else:
        reason = "v4_inventory_unavailable" if not provenance else "local_git_unavailable"
        static = {name: {"status": "missing", "reason": reason} for name in source.PREDICATES}
    observed = {**static, **runtime, **report.observe_report(record)}
    _require(len(observed) == len(predicates) and observed.keys() == set(predicates))
    results = [{**{k: v for k, v in blank.items() if k != "decision_sha256"},
                **observed[blank["predicate"]]} for blank in blanks]
    artifact = {**scope, "case": case, "source_provenance": provenance,
                "inventory_sha256": digest, "decisions_sha256": access.decisions_sha256,
                "opportunities": results, "score_effect": "none",
                "gaps": [row["predicate"] for row in results if row["status"] in ("missing", "failed")]}
    return {"boundary.json": blind._encode(artifact)}


def review_continuity(store, *, reviewer, current_review, current_operator,
                      decisions: Path | None = None, repo: Path | None = None):
    """Project in memory and recheck live authority and row pins before release."""
    return _with_custody(
        store, reviewer=reviewer, current_review=current_review,
        current_operator=current_operator, project=partial(_project, decisions=decisions, repo=repo),
    )


def _with_custody(store, *, reviewer, current_review, current_operator, project):
    """Keep legacy private study callers on their existing admission path."""
    return _read_under_access(
        store, resolve=partial(review._live, reviewer, current_review, current_operator),
        project=project,
    )


def _read_under_access(store, *, resolve, project, finalize=None):
    """Trusted in-process only: recheck authority and exact records before release."""
    try:
        _require(type(store) is ComprehensiveRunStore and store.placeholder == "%s")
        access = resolve()
        b = access.run
        with store._connection() as connection:
            _require(resolve() == access)
            reservation = review._reservation(connection.cursor(), access)
        _require(resolve() == access)
        record = store.load_without_maintenance(b.run_id)
        identity = record["identity"]
        _require(record["integrity_sha256"] == access.integrity and record["revision"] == access.revision
                 and record["updated_at"] == reservation[3] and record["service_id"] == "comprehensive"
                 and record["status"] == "review_required" and record["terminal"] is True
                 and record["human_review_completed"] is False and record["client_delivery_allowed"] is False
                 and record["human_review_required"] is True
                 and _anonymous(record) and not record.get("review_history")
                 and all(record.get(key) is None for key in (
                     "review_decision", "accepted_edition", "approved_delivery_package",
                     "operator_approved_edition", "operator_approval_history", "operator_delivery_edition",
                     "delivery_authorization",
                 ))
                 and all(identity[k] == getattr(b, k) for k in
                         ("run_id", "repository", "customer_id", "project_id", "commit_sha", "evidence_ledger_id")))
        _require(resolve() == access)
        result = project(access, record, reservation)
        with store._connection() as connection:
            cur = connection.cursor()
            _require(resolve() == access)
            _require(review._reservation(cur, access, lock=True) == reservation)
            _require(resolve() == access)
            _check_window(access)
            if finalize is not None:
                # Join the authoritative session transition before dropping
                # the final reservation, history and unissued-run locks.
                result = finalize(result)
        _check_window(access)
        return result
    except Exception:
        raise PermissionError("continuity_review_unavailable") from None
