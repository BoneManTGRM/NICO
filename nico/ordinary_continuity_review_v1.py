"""Private, non-scoring review of one enrolled specialist compatibility start.

Only the authenticated custody job may call this reader. An origin export,
requester session or report cannot authorize specialist review. No discovery
by repository, URL, customer-supplied role, or report contents.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import re

from nico.admin_security import require_comprehensive_operator
from nico.comprehensive_run_store import (
    _decode_json_object_payload, _public_intake_payload_sha256,
    _review_history_sha256,
)
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.ordinary_architecture_approval import _digest as valid_digest
from nico.ordinary_architecture_receipt import VERSION as V4, _digest, evaluation_input, valid_receipt
from nico.ordinary_architecture_review_export import _check_window, _require
from nico.ordinary_continuity_witness_v1 import FIELD, INTAKE, REPOSITORY, SPECIALISTS
from nico.ordinary_requester_capture_lease_v1 import STAGE, _exact_snapshot
from nico.repository_snapshot import repository_snapshot_id
from nico.self_serve_candidate.run_identity import is_canonical_run_id
from nico.source_architecture_evidence_v1 import verified_observation

RULE = "nico.pinned-compatibility-continuity.v1"
ROUTE = "/start-job"
_START = ("entry", "reservation", "creation", "before_start_recovery", "after_start_reconciliation")
PREDICATES = (*_START, "snapshot", "architecture_input")


@dataclass(frozen=True, slots=True, repr=False)
class ContinuityAccess:
    """Live purpose-specific custodian binding. Pins are independent of the report.

    entry_sha256 is optional and must come from authenticated observation of
    the actual redirect and corresponding intake. Never derive it from a URL,
    the reservation, the checker, or the mere intent to exercise this route.
    """
    reviewer: str
    expires_at: datetime
    retain_until: datetime
    integrated_tree: str
    case_id: str
    enrollment_sha256: str
    run: RunBinding
    revision: int
    integrity: str
    request_sha256: str
    entry_sha256: str | None = None
    inventory_sha256: str | None = None
    decisions_sha256: str | None = None


def _live(reviewer, current_review, current_operator):
    access = current_review()
    _require(type(access) is ContinuityAccess and type(access.run) is RunBinding
             and type(reviewer) is str and reviewer.strip()
             and type(access.reviewer) is str and access.reviewer == reviewer)
    _check_window(access)
    credential = current_operator()
    _require(type(credential) is str and credential.strip())
    allowed, operator = require_comprehensive_operator(credential)
    _require(allowed and operator.get("authority") in (*SPECIALISTS, "nico_admin"))
    run = access.run
    _require(is_canonical_run_id(run.run_id) and run.repository.isascii()
             and run.repository.lower() == REPOSITORY
             and run.evidence_ledger_id == "ledger_comprehensive_" + run.run_id.removeprefix("comprun_")
             and all(type(x) is str and x.strip() and len(x) <= 512
                     for x in (access.case_id, run.customer_id, run.project_id))
             and all(re.fullmatch("[0-9a-f]{40}", x) and x.strip("0")
                     for x in (run.commit_sha, run.snapshot_tree_sha, access.integrated_tree))
             and type(access.revision) is int and access.revision > 1
             and valid_digest(access.integrity) and valid_digest(access.enrollment_sha256)
             and access.request_sha256.startswith("sha256:") and valid_digest(access.request_sha256[7:])
             and all(x is None or valid_digest(x) for x in
                     (access.entry_sha256, access.inventory_sha256, access.decisions_sha256)))
    return replace(access, expires_at=access.expires_at.astimezone(UTC),
                   retain_until=access.retain_until.astimezone(UTC))


def _reservation(cur, access, *, lock=False):
    # A private requester run is never an alternative source for this case.
    # Read the commitment alongside the run. Never create a legacy commitment.
    b = access.run
    cur.execute("""
        SELECT i.payload,i.request_sha256,i.accepted_commit_sha,i.attempt_count,
               h.event_count,h.chain_sha256,r.updated_at
          FROM nico_comprehensive_runs r
          JOIN nico_comprehensive_intake_reservations i ON i.run_id=r.run_id
          JOIN nico_comprehensive_review_history_commitments h ON h.run_id=r.run_id
         WHERE r.run_id=%s AND r.repository=%s AND r.customer_id=%s AND r.project_id=%s
           AND r.commit_sha=%s AND r.evidence_ledger_id=%s AND r.revision=%s AND r.integrity_sha256=%s
           AND r.terminal AND r.status='review_required' AND i.status='accepted'
           AND NOT EXISTS (SELECT 1 FROM nico_self_serve_report_grants g WHERE g.run_id=r.run_id)
    """ + (" FOR UPDATE OF r,i,h" if lock else ""),
                (b.run_id, b.repository, b.customer_id, b.project_id, b.commit_sha,
                 b.evidence_ledger_id, access.revision, access.integrity))
    row = cur.fetchone()
    _require(row is not None and row[1] == access.request_sha256
             and row[4] == 0 and row[5] == _review_history_sha256([]))
    payload = _decode_json_object_payload(row[0])
    _require("requester_binding" not in payload)
    return payload, row[2], row[3], row[6]


def _fact(status, reason, proof=None):
    result = {"status": status, "reason": reason}
    if proof is not None:
        result["sha256"] = _digest(proof)
    return result


def _start(access, record, reservation):
    b = access.run
    rows = specialist_start_facts(b, access.request_sha256, record, reservation)
    # An independently authenticated entry event binds the browser hop to
    # this exact request. A specialist POST alone cannot satisfy this row.
    event = {"rule": RULE, "route": ROUTE, "target": "/assessment", "fresh": True,
             "pin": b.commit_sha, "intake": INTAKE, "run_id": b.run_id,
             "request_sha256": access.request_sha256, "enrollment_sha256": access.enrollment_sha256}
    rows["entry"] = (_fact("missing", "authenticated_redirect_missing") if not access.entry_sha256
                     else _fact("verified", "redirect_joined", event) if _digest(event) == access.entry_sha256
                     else _fact("failed", "redirect_binding_mismatch"))
    return rows


def specialist_start_facts(b, request_sha256, record, reservation):
    """Reconcile the stored specialist start without inferring review or browser authority."""
    payload, accepted, attempts, _ = reservation
    rows = {k: _fact("missing", "leased_creation_unobserved") for k in _START[1:]}
    fact = payload.get(FIELD)
    if (accepted != b.commit_sha or type(attempts) is not int or attempts < 1
            or payload.get("provider") != "github" or payload.get("requested_access_mode") != "anonymous_public"
            or any(payload.get(k) != record["identity"][k] for k in
                   ("run_id", "repository", "customer_id", "project_id", "assessment_depth", "report_language"))):
        rows["reservation"] = _fact("failed", "reservation_mismatch")
        return rows
    if fact is None:
        rows["reservation"] = _fact("missing", "specialist_admission_unobserved")
        return rows
    if (type(fact) is not dict or fact.get("role") not in SPECIALISTS
            or fact.get("request_sha256") != request_sha256 or fact.get("pin") != b.commit_sha
            or fact.get("run_id") != b.run_id or fact.get("ledger") != b.evidence_ledger_id):
        rows["reservation"] = _fact("failed", "reservation_mismatch")
        return rows
    rows["reservation"] = _fact("verified", "specialist_post_bound", fact)
    rows["reservation"].update(role=fact["role"], attempts=attempts)
    created = fact.get("created")
    if created is None:
        return rows
    if (type(created) is not dict or created.get("role") not in (*SPECIALISTS, None)
            or created.get("method") not in ("POST", "GET")
            or type(created.get("attempt")) is not int or not 1 <= created["attempt"] <= attempts
            or (created["method"] == "GET" and created["attempt"] == 1)
            or type(created.get("revision")) is not int or created["revision"] != 1
            or not valid_digest(created.get("integrity"))
            or created.get("identity_sha256") != _public_intake_payload_sha256(record["identity"])):
        rows["creation"] = _fact("failed", "leased_creation_mismatch")
        return rows
    if created.get("role") is None:
        rows["creation"] = _fact("missing", "specialist_creation_unobserved")
        return rows
    rows["creation"] = _fact("verified", "canonical_insert_bound", created)
    rows["creation"].update(role=created["role"], attempt=created["attempt"], method=created["method"],
                            revision=created["revision"], integrity_sha256=created["integrity"])
    rows["before_start_recovery"] = (
        _fact("not_applicable", "first_lease_created_run") if created["attempt"] == 1
        else _fact("verified", "reclaimed_lease_" + created["method"].lower(), created))
    completion = fact.get("completion") or {}
    if not isinstance(completion, dict) or not completion.get("role"):
        rows["after_start_reconciliation"] = _fact("missing", "specialist_completion_unobserved")
    elif completion["role"] not in SPECIALISTS or completion.get("method") not in ("GET", "POST"):
        rows["after_start_reconciliation"] = _fact("failed", "completion_scope_mismatch")
    elif (completion.get("path") == "canonical_reconciliation"
          and completion["method"] == "GET" and completion.get("reused") is True):
        rows["after_start_reconciliation"] = _fact("verified", "status_reconciled_existing_run", fact)
    elif (completion.get("path") == "lease_owner" and created["attempt"] < attempts
          and completion.get("reused") is True):
        rows["after_start_reconciliation"] = _fact("verified", "later_lease_matched_existing_run", fact)
    elif (completion.get("path") == "lease_owner" and created["attempt"] == attempts
          and completion["method"] == created["method"] and completion.get("reused") is False):
        rows["after_start_reconciliation"] = _fact("not_applicable", "creating_lease_completed")
    else:
        rows["after_start_reconciliation"] = _fact("failed", "completion_path_mismatch")
    reconciled = rows["after_start_reconciliation"]
    if reconciled["status"] in ("verified", "not_applicable"):
        reconciled.update(role=completion["role"], method=completion["method"], path=completion["path"])
    return rows


def observe(access, record, reservation):
    """Separate enrolled identity from observed evidence and never assign a grade."""
    rows = _start(access, record, reservation)
    b, stages = access.run, record["stage_results"]
    rows["architecture_input"] = _fact("missing", "snapshot_unconfirmed")
    key = "snapshot"
    try:
        for stage_id in ("immutable_repository_snapshot", STAGE):
            stage = stages[stage_id]
            if (stage_id not in record["completed_stages"] or stage["status"] != "complete"
                    or stage["stage_id"] != stage_id or any(stage[k] != getattr(b, k) for k in
                    ("run_id", "repository", "commit_sha", "evidence_ledger_id"))):
                raise ValueError
            if stage_id != STAGE:
                if not _exact_snapshot(stage["snapshot"], b, repository_snapshot_id(b.run_id, b.repository)):
                    raise ValueError
                rows[key] = _fact("verified", "exact_git_snapshot", stage["snapshot"])
                key = "architecture_input"
        repo = stages[STAGE]["repository_evidence"]
        receipt = repo["architecture_receipt"]
        if receipt["version"] != V4:
            rows[key] = _fact("missing", "v4_unavailable")
            return rows, None
        snapshot = stages["immutable_repository_snapshot"]["snapshot"]
        identity = {k: snapshot[k] for k in ("run_id", "repository", "customer_id", "project_id",
                                              "snapshot_id", "commit_sha", "tree_sha")}
        context = {**record["identity"], "prior_stage_results": stages}
        if (repo["status"] != "attached" or repo["idempotent_reuse"] is not False
                or not repo["evidence_id"] or repo["snapshot_commit_sha"] != b.commit_sha
                or repo["snapshot_tree_sha"] != b.snapshot_tree_sha or not valid_receipt(receipt, identity)
                or any(repo[k] != identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "snapshot_id"))
                or any(k in repo and repo[k] != getattr(b, k) for k in ("commit_sha", "evidence_ledger_id"))):
            raise ValueError
        # A bounded specialist capture can miss modules while still committing
        # to the complete Git inventory. Independently re-read only the pinned
        # source members; never promote the partial receipt to evaluator input.
        if receipt["status"] != "verified":
            rows[key] = _fact("missing", "v4_" + receipt["status"], receipt)
            if not receipt["facts"]:
                return rows, None
            observation = verified_observation(repo, context)
            if not observation or observation["observation_sha256"] != receipt["facts"]["observation_sha256"]:
                raise ValueError
            return rows, receipt
        if evaluation_input(receipt, repo, context) is None:
            raise ValueError
        rows[key] = _fact("verified", "receipt_observation_rejoined", receipt)
        return rows, receipt
    except KeyError:
        rows[key] = _fact("missing", key + "_unavailable")
    except (TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        rows[key] = _fact("failed", key + "_mismatch")
    return rows, None
