"""One private, in-memory origin-review input from an unissued Ordinary draft.

Server-side only. Neither the run locator, an issued PDF nor a content digest
authorizes this read. There is no request, file or environment evidence input.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
import json

from nico.exact_source_python_measurement_v1 import NICO, RunBinding, _path
from nico.ordinary_architecture_receipt import _fold, evaluation_input
from nico.ordinary_requester_capture_lease_v1 import STAGE, _anonymous, _exact_snapshot
from nico.repository_snapshot import repository_snapshot_id
from nico.self_serve_candidate.provider_download import RepositoryScope, VerifiedSession
from nico.self_serve_candidate.report_store import BoundRun, RequesterReportStore
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.run_identity import is_requester_run_id


@dataclass(frozen=True, slots=True, repr=False)
class OriginReviewAccess:
    """Live custodian decision for this purpose only, never requester data."""

    run: BoundRun
    reviewer: str
    expires_at: datetime
    retain_until: datetime
    tree: str
    receipt_sha256: str
    snapshot_id: str
    evidence_ledger_id: str


@dataclass(frozen=True, slots=True, repr=False)
class OriginHost:
    """Release-only bindings to the existing requester and custody readers."""

    reports: RequesterReports
    current_session: Callable[[str], VerifiedSession]
    current_review: Callable[[], OriginReviewAccess | None]


_HOST: OriginHost | None = None
_PURPOSE = "nico.ordinary-requester-origin-export.v1"


@dataclass(frozen=True, slots=True, repr=False)
class ReviewExport:
    """Only content goes to the existing custodian-managed evidence.json."""

    content: bytes
    sha256: str
    run_id: str
    repository: str
    commit: str
    tree: str
    snapshot_id: str
    receipt_sha256: str
    observation_sha256: str
    evidence_ledger_id: str
    customer_id: str
    project_id: str

    def __reduce_ex__(self, protocol):
        raise TypeError("architecture_review_export_not_serializable")


def _require(condition):
    if not condition:
        raise PermissionError("architecture_review_unavailable")


def _check_window(access):
    now = datetime.now(UTC)
    for end in (access.expires_at, access.retain_until):
        _require(type(end) is datetime and end.utcoffset() is not None and now < end)


def _live_access(reviewer, current_review):
    access = current_review()
    _require(type(access) is OriginReviewAccess and type(access.run) is BoundRun
             and type(reviewer) is str and reviewer.strip()
             and type(access.reviewer) is str and access.reviewer == reviewer)
    _check_window(access)
    run = access.run
    # Dataclass equality alone accepts booleans and floats as integer IDs.
    _require(type(run.scope) is RepositoryScope and all(type(value) is int and value > 0 for value in
             (run.actor_id, run.scope.repository_id, run.scope.installation_id, run.scope.app_id)))
    _require(is_requester_run_id(run.run_id) and run.terminal is True and run.status == "review_required"
             and run.repository.isascii() and run.repository.casefold() == NICO
             and type(run.revision) is int and run.revision > 0)
    # Same-zone datetime equality ignores fold during a repeated local hour.
    _require(access.expires_at <= access.retain_until
             and access.snapshot_id == repository_snapshot_id(run.run_id, run.repository)
             and access.evidence_ledger_id == "ledger_comprehensive_" + run.run_id.removeprefix("comprun_"))
    return replace(access, expires_at=access.expires_at.astimezone(UTC),
                   retain_until=access.retain_until.astimezone(UTC))


def _live_session(run, current_session):
    session = current_session(run.run_id)
    _require(type(session) is VerifiedSession and type(session.actor_id) is int and session.actor_id == run.actor_id)
    return session


def _authorize(reports, reviewer, current_session, current_review):
    access = _live_access(reviewer, current_review)
    run = access.run
    session = _live_session(run, current_session)
    # Same accepted requester, installation, live standing and pinned policy
    # as the private requester reader. No persisted or supplied token fallback.
    _require(reports._authorized(run.run_id, session) == run and _live_session(run, current_session) == session)
    _require(_live_access(reviewer, current_review) == access)
    return access, session


def _draft(store, cur, run, *, lock=False):
    _require(store._bound(cur, run.run_id, lock=lock) == run)
    # A draft has no pair yet. Refuse even prepared, revoked, expired or
    # cleaned grants, including those attached to an older run revision.
    cur.execute("""
        SELECT r.evidence_ledger_id, r.updated_at, h.event_count, h.chain_sha256
          FROM nico_comprehensive_runs r
          JOIN nico_comprehensive_review_history_commitments h ON h.run_id=r.run_id
         WHERE r.run_id=%s AND r.revision=%s AND r.integrity_sha256=%s
           AND NOT EXISTS (SELECT 1 FROM nico_self_serve_report_grants g WHERE g.run_id=r.run_id)
    """, (run.run_id, run.revision, run.integrity))
    pins = cur.fetchone()
    _require(pins is not None and pins[0] == "ledger_comprehensive_" + run.run_id.removeprefix("comprun_"))
    return tuple(pins)


def _encode(proof, receipt):
    # An observation can include provider declarations, JS literals and
    # parser notes. Limit the private file to the producer's v2 contract.
    _require(type(proof) is dict and set(proof) == {
        "version", "receipt", "source_modules", "package_manifests", "python_import_base_matches",
        "import_classifications", "runtime_verified", "ownership_verified",
    })
    _require(proof["version"] == "nico.architecture-evaluator-input.v2"
             and proof["runtime_verified"] is False and proof["ownership_verified"] is False
             and receipt["version"] == "nico.ordinary-architecture-receipt.v4"
             and proof["receipt"] == receipt)
    _require(all(_path(path) for group in ("source_modules", "package_manifests") for path in proof[group]))
    names = set()
    for row in proof["import_classifications"]:
        base = row["base"]
        if row["source"].lower().endswith(".py"):
            suffix = base.lstrip(".")
            _require(base and (not suffix or all(part.isidentifier() for part in suffix.split("."))))
            if suffix == base:
                names.add(_fold(base.split(".", 1)[0]))
        else:
            _require(base == "")
    imports = receipt["facts"]["imports"]
    _require(set(imports["shadowed"]) | set(imports["ambiguous"]) <= names)
    return json.dumps(proof, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read(store, run, guard, *, target=None):
    # One repeatable read of the accepted reservation, review commitment
    # and canonical compressed payload. Do not invoke the issuer or scorer.
    with store._transaction() as cur:
        guard()
        pins = _draft(store, cur, run)
        _require(pins[2] == 0)
        guard()
        records = []
        source = store._protected_source(cur, run, score_records=records)
        _require(source is not None and len(records) == 1)
        record = records.pop()
    identity, stages = record["identity"], record["stage_results"]
    _require(record["service_id"] == "comprehensive" and _anonymous(record)
             and not record.get("review_history") and record.get("human_review_required") is True
             and record["updated_at"] == pins[1] and identity["evidence_ledger_id"] == pins[0])
    for name in ("immutable_repository_snapshot", STAGE):
        stage = stages[name]
        _require(name in record["completed_stages"] and stage["status"] == "complete"
                 and stage["stage_id"] == name and all(stage[k] == identity[k] for k in
                     ("run_id", "repository", "commit_sha", "evidence_ledger_id")))
    binding = RunBinding(run.repository, run.run_id, run.commit, source.tree_sha, pins[0],
                         identity["customer_id"], identity["project_id"])
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    _require(_exact_snapshot(snapshot, binding, repository_snapshot_id(run.run_id, run.repository)))
    repo = stages[STAGE]["repository_evidence"]
    _require(repo["status"] == "attached" and repo["evidence_id"] and repo["idempotent_reuse"] is False
             and all(repo[k] == identity[k] for k in ("customer_id", "project_id"))
             and all(k not in repo or repo[k] == identity[k] for k in ("commit_sha", "evidence_ledger_id")))
    # Rehash the observation and rejoin its sites with the original v4
    # supplement. Never serialize the observation or a caller's projection.
    receipt = repo["architecture_receipt"]
    proof = evaluation_input(receipt, repo, {**identity, "prior_stage_results": stages})
    export = _protected_export(binding, proof, receipt)
    expected = None
    if target is not None:
        from nico import ordinary_architecture_approval as approval
        from nico import ordinary_architecture_decision as decision
        from nico import ordinary_architecture_receipt as receipts
        from nico import source_architecture_evidence_v1 as observer

        # No replacement receipt or projected source is emitted. Only these
        # two fields of a v1 observation vary for a fresh run of the exact
        # same revision. Keep every site, origin, shadow and gap commitment.
        _require(decision.origin_status(proof) == "verified")
        release = approval._RELEASE
        policy = approval._verified_release(release)
        _require(policy and policy.acceptance_sha256 and policy.active(datetime.now(UTC)))
        changed = {"run_id": target, "snapshot_id": repository_snapshot_id(target, run.repository)}
        next_identity = {**receipt["identity"], **changed}
        observation = repo["architecture_evidence"]["source_observation"]
        observation_pin = observer._digest({**observation, **changed})
        next_facts = {**receipt["facts"], "observation_sha256": observation_pin}
        payload = {k: v for k, v in receipt.items() if k != "digest"}
        expected_pin = receipts._digest({**payload, "identity": next_identity, "facts": next_facts})
        expected = decision.run_commitment(decision.acceptance(release), next_identity,
                                           "ledger_comprehensive_" + target.removeprefix("comprun_"),
                                           expected_pin, next_facts["scope_sha256"])
    return pins, export, expected


def _protected_export(binding, proof, receipt):
    """Same byte projection for both protected draft paths. Never issue authority."""
    snapshot_id = repository_snapshot_id(binding.run_id, binding.repository)
    expected = {key: getattr(binding, key) for key in
                ("run_id", "repository", "commit_sha", "customer_id", "project_id")}
    expected.update(tree_sha=binding.snapshot_tree_sha, snapshot_id=snapshot_id)
    _require(receipt["identity"] == expected and receipt["status"] == "verified"
             and receipt["eligible"] == receipt["observed"] > 0 and not receipt["missing"]
             and not receipt["facts"]["gaps"] and binding.evidence_ledger_id ==
             "ledger_comprehensive_" + binding.run_id.removeprefix("comprun_"))
    data = _encode(proof, receipt)
    return ReviewExport(data, sha256(data).hexdigest(), binding.run_id, binding.repository, binding.commit_sha,
                        binding.snapshot_tree_sha, snapshot_id, receipt["digest"],
                        receipt["facts"]["observation_sha256"], binding.evidence_ledger_id,
                        binding.customer_id, binding.project_id)


def _origin_scope(access):
    body = asdict(access)
    for key in ("expires_at", "retain_until"):
        body[key] = body[key].isoformat()
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def export_origin_review(*, token, credential) -> ReviewExport:
    """Private requester draft. Provider authorization never establishes review rights."""
    return _authorized_read(token, credential)


def prospective_run_scope(*, token, credential, target_request) -> tuple[str, str]:
    """Only signing coordinates for a distinct, already verified pending intent.

    Use during the same private requester-origin session, before submission
    can dispatch capture. No grant, run, reservation or application is written.
    """
    _require(target_request is not None)
    return _authorized_read(token, credential, target_request=target_request)


def _pending_target(request, reports, run):
    import os
    from nico.self_serve_candidate.pending_intake import PendingIntake
    from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff, _key
    from scripts import ordinary_reviewer_sessions_v1 as sessions

    host = sessions._INSTANCE
    host._check()
    handoff = request.app.state.ordinary_origin_handoff
    _require(request.app is host.app and handoff is host.handoff and type(handoff) is OrdinaryRequesterHandoff
             and handoff.reports is reports and not handoff._pilot)
    key = _key(request)
    actor, record = handoff._read_session(key)
    target = record["target"]
    credential = handoff._credential(key)
    intake = PendingIntake(**record["intake"])
    _require(credential is not None and actor == run.actor_id and record["accepted"] is False
             and intake.with_current_terms(os.environ["NICO_REQUESTER_TERMS_REVISION"]).permission_attested
             and is_requester_run_id(record["run_id"]) and record["run_id"] != run.run_id
             and target["repository"] == run.repository and target["commit"] == run.commit
             and target["standing"] == {"actor_id": actor, **asdict(run.scope)}
             and handoff._fresh_target(key, actor, record, credential.session)
             and handoff._credential(key) is credential)
    return record["run_id"]


def _authorized_read(token, credential, *, target_request=None):
    from scripts import ordinary_reviewer_enrollment_v1 as enrollment

    reason = "origin_host_unconfigured"
    try:
        host = _HOST
        _require(type(host) is OriginHost)
        reports = host.reports
        _require(type(reports) is RequesterReports and type(reports.store) is RequesterReportStore
                 and reports.store.dialect == "postgres" and reports.store.pilot is False
                 and reports.delivery_ready is True)
        reason = "origin_scope_unavailable"
        pins = enrollment._trust()
        access = _live_access(pins.reviewer, host.current_review)
        scope = _origin_scope(access)
        reason = "origin_standing_unavailable"
        pair = enrollment._live_pair(token, credential, scope_sha256=scope, purpose=_PURPOSE)

        def guard():
            _require(_live_access(pins.reviewer, host.current_review) == access
                     and enrollment._live_pair(token, credential, scope_sha256=scope, purpose=_PURPOSE) == pair
                     and enrollment._trust() is pins and _HOST is host)
            _check_window(access)

        reason = "origin_requester_access_unavailable"
        current, session = _authorize(reports, pins.reviewer, host.current_session, host.current_review)
        _require(current == access)
        reason = "origin_draft_or_projection_unverified"
        target = _pending_target(target_request, reports, access.run) if target_request is not None else None
        draft, export, expected = _read(reports.store, access.run, guard, target=target)
        _require((export.tree, export.snapshot_id, export.receipt_sha256, export.evidence_ledger_id)
                 == (access.tree, access.snapshot_id, access.receipt_sha256, access.evidence_ledger_id))
        reason = "origin_draft_changed"
        with reports.store._transaction(write=True) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _require(_draft(reports.store, cur, access.run, lock=True) == draft)
            with enrollment._decision_boundary(pins) as transaction:
                transaction.limit(access.expires_at)
                # A session can survive withdrawal of repository or installation
                # access. Check the provider again after waiting for both locks.
                reason = "origin_requester_access_changed"
                _require(_authorize(reports, pins.reviewer, host.current_session,
                                    host.current_review) == (access, session))
                reason = "origin_disclosure_denied"
                guard()
                if target is not None:
                    _require(_pending_target(target_request, reports, access.run) == target)
                    cur.execute("""SELECT NOT EXISTS (SELECT 1 FROM nico_comprehensive_runs WHERE run_id=%s)
                                   AND NOT EXISTS (SELECT 1 FROM nico_comprehensive_intake_reservations
                                                   WHERE run_id=%s)""", (target, target))
                    _require(cur.fetchone() == (True,))
                    guard()
        _check_window(access)
        return export if target is None else expected
    except Exception:
        raise PermissionError(reason) from None
