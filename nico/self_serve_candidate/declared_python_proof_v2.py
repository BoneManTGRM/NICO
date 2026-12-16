"""Operator-only v2 acceptance. Never render, issue, revoke or extend an edition."""
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json

from nico import declared_python_policy_v2 as policy
from nico import ordinary_score_inputs as inputs
from nico.controlled_intake_v2 import Hold
from nico.controlled_start_receipt_v2 import require_delivery_start
from nico.final_score_delivery_v1 import require_final_seven_controls

from .download_binding import DownloadUnavailable
from .pair_retention import verified_time
from .report_store import LOCALES, _GRANT_REJECTIONS, _SELECT_GRANT, _grant_fingerprint, _unique_fields
from .requester_reports import RequesterReports, _BufferedPdf


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _scores(assessment, workflow, hold):
    sections = assessment["sections"]
    values = {row["id"]: row["presented_score"] for row in sections}
    _require(len(sections) == 7 and values.keys() == inputs._CONTROLS
             and all(inputs._score(value) for value in values.values()), "unsupported controls")
    proof = {row["id"]: row["score_input_provenance"] for row in sections
             if row["id"] in ("architecture_debt", "velocity_complexity")}
    arch, capacity = proof["architecture_debt"], proof["velocity_complexity"]
    record = arch["declared_measurement"]
    pins = hold.pins
    _require(arch["version"] == capacity["architecture_policy"] == record["version"] == policy.VERSION
             and record["assurance"] == "first_party"
             and record["qualification_sha256"] == pins.qualification_sha256
             and record["deployed_commit_sha"] == pins.deployment_commit
             and record["deployed_tree_sha"] == pins.deployment_tree
             and record["request_sha256"] == hold.request_sha256
             and record["evidence_ledger_id"] == hold.evidence_ledger_id, "wrong first-party adoption")
    # require_final_seven_controls has replayed the entire Git workflow
    # inventory and both original provider receipts via report_record.
    scope = workflow["identity"]
    _require(workflow["status"] == "verified" and workflow["inventory_complete"] is True
             and workflow["eligible"] == workflow["observed"] > 0
             and workflow["missing"] == workflow["unsupported"] == 0
             and scope["tree_sha"] == pins.tree_sha and scope["commit_sha"] == hold.commit_sha
             and scope["run_id"] == hold.run_id and scope["repository"] == hold.repository
             and capacity["receipt_sha256"] == workflow["digest"], "incomplete workflow evidence")
    architecture, ci = values["architecture_debt"], values["ci_cd"]
    _require(record["score"] == arch["accepted_score"] == capacity["architecture_score"] == architecture
             and ci == capacity["ci_score"]
             and values["velocity_complexity"] == inputs.capacity_score(architecture, ci),
             "capacity calculation mismatch")
    return values


def _bound(reports, hold, current_session):
    _require(type(reports) is RequesterReports and reports.delivery_ready and not reports.store.pilot
             and reports.store.dialect == "postgres" and type(hold) is Hold, "private v2 service required")
    session = current_session(hold.run_id)
    run = reports._authorized(hold.run_id, session)
    _require(run.terminal and run.status == "review_required" and run.repository == hold.repository
             and run.commit == hold.commit_sha and run.run_id == hold.run_id
             and hold.customer_id == f"github-user-{run.actor_id}"
             and hold.project_id == f"github-repository-{run.scope.repository_id}", "wrong requester run")
    return session, run


def _pair_digest(hold, run, authority_json, seals_json, proof):
    # Physical confirmation may follow the original proof. Bind everything
    # else, including both distinct request digests and the adopted source.
    authority = json.loads(authority_json, object_pairs_hook=_unique_fields)
    authority.pop("physical_pair_verified_at_utc", None)
    seals = json.loads(seals_json, object_pairs_hook=_unique_fields)
    body = [asdict(hold), asdict(run), authority, seals, proof]
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def verify_pair(reports, request, hold, *, current_session, saved):
    """Read back both previously approved downloads, including physically saved bytes."""
    _require(type(saved) is dict and saved.keys() == set(LOCALES)
             and all(type(body) is bytes for body in saved.values()), "two saved editions required")
    session, run = _bound(reports, hold, current_session)
    store = reports.store
    decision = require_delivery_start(hold, store)
    with store._transaction() as cur:
        records = []
        source = store._protected_source(cur, run, score_records=records)
        _require(source and source.tree_sha == hold.pins.tree_sha and source.conformance
                 and source.conformance[0][1] == policy.VERSION and len(records) == 1, "wrong disclosure")
        record = records[0]
        _require(record["identity"]["evidence_ledger_id"] == hold.evidence_ledger_id, "wrong ledger")
        assessment = require_final_seven_controls(record)
        repo = record["stage_results"]["repository_and_delivery_evidence"]["repository_evidence"]
        workflow = repo["workflow_receipt"]
        values = _scores(assessment, workflow, hold)
        grant = store._grant(cur, run, replace(source, scores=assessment))
        _require(grant and grant.state == "active" and grant.sources, "active sealed pair required")
        seals = {}
        for locale in LOCALES:
            # This calls the strict certificate, disclosure and seven printed
            # score-cell verifiers on the retained bytes for each language.
            edition = store._retained(cur, run, locale, grant)
            body = saved[locale]
            seal = sha256(body).hexdigest()
            _require(body == edition.content and seal == edition.binding.sha256_hex
                     and len(body) == edition.binding.size, "saved edition differs from seal")
            seals[locale] = dict(sha256=seal, size=len(body))
    for locale in LOCALES:
        response = reports.read(request, run_id=run.run_id, locale=locale, action="download",
                                session=session, current_session=current_session)
        cache = {s.strip().lower() for s in response.headers.get("cache-control", "").split(",")}
        _require(response.status_code == 200 and response.body == saved[locale]
                 and response.headers.get("content-language") == locale
                 and response.headers.get("content-type") == "application/pdf"
                 and {"private", "no-store"} <= cache, "private download mismatch")
    _require(decision == require_delivery_start(hold, store)
             and _bound(reports, hold, current_session) == (session, run), "authority changed")
    store._confirm_active(run, grant)
    proof = dict(run_id=run.run_id, revision=run.revision, source_commit=run.commit, tree=source.tree_sha,
                 ledger=hold.evidence_ledger_id, policy=policy.VERSION, adoption_sha256=decision,
                 workflow_digest=workflow["digest"], workflow_files=workflow["observed"],
                 controls=values, editions=seals)
    proof["pair_sha256"] = _pair_digest(hold, run, grant.authority_json, grant.seals_json, proof)
    return proof


def _withdrawal(store, run, seals, reason):
    with store._transaction() as cur:
        cur.execute(_SELECT_GRANT.replace("?", store.p), (run.run_id, run.revision))
        row = cur.fetchone()
        _require(row and json.loads(row[2], object_pairs_hook=_unique_fields) == seals, "pair not identified")
        authority = json.loads(row[1], object_pairs_hook=_unique_fields)
        _require(all(authority[key] == value for key, value in asdict(run).items()), "grant changed")
        start = authority.get("physical_pair_verified_at_utc")
        deadline = verified_time(start) + timedelta(hours=24) if start is not None else None
        now = datetime.now(UTC)
        # A missing tombstone, failed provider login, cleanup or an outage
        # must not be reported as proof of both independent access controls.
        _require("physical_pair_cleaned_at_utc" not in authority and (
            (reason == "expired" and row[0] == "active" and deadline is not None and now >= deadline)
            or (reason == "revoked" and row[0] == "revoked" and (deadline is None or now < deadline))),
            "requested denial cause not established")
        return tuple(row)


def _denied_read(reports, request, run, session, current_session, locale, action, pending, expected):
    # RequesterReports.read checks the session immediately after standing.
    # Observe only the subsequent synchronous grant lookup for this one read.
    token = None

    def checked_session(run_id):
        nonlocal token
        current = current_session(run_id)
        _require(run_id == run.run_id and current == session, "session changed")
        if token is None:
            token = _GRANT_REJECTIONS.set(())
        return current

    try:
        reports.read(request, run_id=run.run_id, locale=locale, action=action, session=session,
                     current_session=checked_session, buffered_pdf=pending)
    except DownloadUnavailable:
        seen = _GRANT_REJECTIONS.get()
        _require(token is not None and len(seen) == 1 and seen[0][:2] == expected,
                 "grant rejection not established")
        return seen[0][2]
    finally:
        if token is not None:
            _GRANT_REJECTIONS.reset(token)
    raise ValueError("denial not established")


def verify_denial(reports, request, hold, *, current_session, proof, reason):
    """Read-only. Observe each denial separately, never alter a grant to create evidence."""
    session, run = _bound(reports, hold, current_session)
    seals = proof["editions"]
    _require(proof["revision"] == run.revision and proof["policy"] == policy.VERSION
             and proof["ledger"] == hold.evidence_ledger_id and proof["run_id"] == run.run_id
             and proof["source_commit"] == run.commit and proof["tree"] == hold.pins.tree_sha
             and seals.keys() == set(LOCALES), "wrong proof scope")
    observed = _withdrawal(reports.store, run, seals, reason)
    original = dict(proof)
    digest = original.pop("pair_sha256", None)
    _require(digest == _pair_digest(hold, run, *observed[1:], original), "wrong pair proof")
    expected = (_grant_fingerprint(run, observed), "retention" if reason == "expired" else "revoked")
    # The unchanged row must already establish the cause before any read.
    previous = datetime.now(UTC)
    checks = {}
    for locale in LOCALES:
        buffered = _BufferedPdf(locale=locale, sha256=seals[locale]["sha256"])
        checks[locale] = {}
        for action, pending in (("download", None), ("progress", buffered)):
            checked = _denied_read(reports, request, run, session, current_session,
                                   locale, action, pending, expected)
            _require(previous <= checked <= datetime.now(UTC), "observation time changed")
            checks[locale][action] = checked.isoformat()
            previous = checked
    _require(_bound(reports, hold, current_session) == (session, run)
             and observed == _withdrawal(reports.store, run, seals, reason), "changed withdrawal")
    return dict(run_id=run.run_id, revision=run.revision, reason=reason,
                pair_sha256=digest, denied_downloads=LOCALES,
                denied_buffered_downloads=LOCALES, checked_at_utc=checks)
