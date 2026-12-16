"""Private operator API. No route, environment switch or default authority.

Provision verify only in trusted server code. It must authenticate the release,
qualification and adoption against the exact Hold, check source pins and return
the independently observed live deployment. The callback must be read-only,
bounded, and must not use the intake transaction. Never load it from input.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import re
from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from nico.comprehensive_run_service import ComprehensiveRunService

from nico.comprehensive_run_store import (
    ComprehensiveRunConflict, MAX_PUBLIC_INTAKE_RESERVATION_BYTES,
    _decode_json_object_payload, _public_intake_payload_json,
    _public_intake_payload_sha256, _terminal_public_intake_payload,
)

POLICY = "nico.declared-python.v2"
_FIELD = "_controlled_v2"


@dataclass(frozen=True, slots=True)
class Pins:
    tree_sha: str
    source_sha256: str
    deployment_commit: str
    deployment_tree: str
    qualification_sha256: str
    policy: str = POLICY


@dataclass(frozen=True, slots=True)
class Hold:
    run_id: str
    evidence_ledger_id: str
    repository: str
    customer_id: str
    project_id: str
    commit_sha: str
    pins: Pins
    request_sha256: str


@dataclass(frozen=True, slots=True)
class Approval:
    hold: Hold
    decision_sha256: str
    live_commit: str
    live_tree: str
    expires_at: datetime


class Verifier(Protocol):
    def __call__(self, hold: Hold, *, store: object) -> Approval | None: ...


def _require(ok):
    if not ok:
        raise ComprehensiveRunConflict("controlled_intake_unverified")


def require_transaction(connection, cursor, placeholder):
    """Never expose a run INSERT before admission is checked."""
    _require(getattr(connection, "autocommit", False) is not True)
    if placeholder == "?" and getattr(connection, "isolation_level", "") is None:
        cursor.execute("BEGIN IMMEDIATE")


def _digest(value, size=64):
    return (type(value) is str and len(value) == size and value != "0" * size
            and re.fullmatch("[0-9a-f]+", value))


def _binding(payload):
    from nico.comprehensive_api_routes import public_intake_identity

    pins = Pins(**payload[_FIELD])
    run, ledger = public_intake_identity(payload)
    commit = payload["expected_commit_sha"]
    _require((run, ledger) == (payload["run_id"], payload["evidence_ledger_id"])
             and payload["repository"] == "BoneManTGRM/NICO"
             and payload["provider"] == "github"
             and payload["requested_access_mode"] == "anonymous_public"
             and payload["authorized"] is True and payload["authorization_confirmed"] is True
             and pins.policy == POLICY
             and all(_digest(v, 40) for v in (commit, pins.tree_sha,
                                               pins.deployment_commit, pins.deployment_tree))
             and _digest(pins.source_sha256) and _digest(pins.qualification_sha256))
    return Hold(run, ledger, payload["repository"], payload["customer_id"],
                payload["project_id"], commit, pins, _public_intake_payload_sha256(payload))


@dataclass(frozen=True, slots=True, repr=False)
class Requester:
    """Server-side handoff only. Never deserialize a form into this object."""
    verified: object
    reports: object
    current_session: object

    def check(self):
        from nico.self_serve_candidate.github_standing_client import check_requester
        from nico.self_serve_candidate.intake_binding import _valid
        from nico.self_serve_candidate.ordinary_intake import VerifiedOrdinaryRequest
        from nico.self_serve_candidate.provider_download import VerifiedSession
        from nico.self_serve_candidate.requester_reports import RequesterReports
        from nico.self_serve_candidate.run_identity import is_requester_run_id

        request = self.verified
        _require(type(request) is VerifiedOrdinaryRequest and request.pilot is False
                 and type(self.reports) is RequesterReports and not self.reports.store.pilot
                 and _valid(request.binding) and is_requester_run_id(request.binding.run_id))
        actor = request.authority
        run = request.binding.run_id
        session = self.current_session(run)
        _require(type(session) is VerifiedSession and session.actor_id == actor.actor_id
                 and request.binding.requester.subject == str(actor.actor_id)
                 and request.binding.repository_id == actor.repository_id)
        with self.reports._client() as client:
            current = check_requester(client, user_token=session.token, actor_id=actor.actor_id,
                                      app_id=actor.app_id, installation_id=actor.installation_id,
                                      repository_id=actor.repository_id)
        pin = self.reports._pinned_scope
        _require(current is not None and current == actor and self.current_session(run) == session
                 and (pin is None or pin.allows_pinned_request(actor.actor_id, current, request.source_commit)))
        return request


def start_scope(approval):
    """Separate, exact, single-run commission. Adoption alone cannot start work."""
    from nico import declared_python_comparison_v2 as c

    return c.digest(c.encode([POLICY, "start", asdict(approval.hold), approval.decision_sha256,
                              c.stamp(approval.expires_at)]))


@contextmanager
def _commission(cursor, store, pair, approval):
    from nico import declared_python_release_v2 as release

    _require(type(pair) is tuple and len(pair) == 2)
    # The caller's transaction already holds the run. Never wait behind a
    # grant cancellation that might itself need this run.
    scope = start_scope(approval)
    with release._access(store, pair, release.START, scope, start_cursor=cursor) as (_, (grant, expiry)):
        receipt = release.require_accepted(cursor, approval.hold.pins.qualification_sha256)
        _require(_digest(grant) and _digest(receipt))
        # Leave a single-use tombstone even if the run is later removed.
        root = release.c.digest(release.c.encode([release.START, approval.hold.run_id]))
        cursor.execute("""INSERT INTO nico_review_heads (root,head,position_index)
                          VALUES (%s,%s,1)""", (root, scope))
        cursor.execute("""INSERT INTO nico_review_decisions
                          (receipt,root,previous,phase,claim,recorded_at,grant_id,expires_at)
                          VALUES (%s,%s,%s,%s,TRUE,clock_timestamp(),%s,%s)""",
                       (scope, root, root, release.START, grant, expiry))
        # Keep the borrowed review transaction active until the reservation
        # write returns. Its continuity deadline can precede the grant expiry.
        yield grant, expiry, receipt


def _prepare(payload, verified, pins):
    from nico.comprehensive_api_routes import _prepare_public_intake_reservation_payload
    from nico.ordinary_report_language_release_v1 import require_new_report_language

    prepared = _prepare_public_intake_reservation_payload(payload)
    require_new_report_language(prepared["report_language"])
    prepared = verified.reservation_payload(prepared)
    prepared[_FIELD] = asdict(pins)
    return prepared


def _accepted_payload(payload, approval, grant, expiry, receipt):
    terminal = _terminal_public_intake_payload(payload)
    terminal["_v2_start"] = dict(scope=start_scope(approval), grant_id=grant,
                                  qualification_receipt=receipt, expires_at=expiry.isoformat())
    terminal[_FIELD] = {**asdict(approval), "expires_at": approval.expires_at.isoformat()}
    return terminal


def recover_committed(service, verified, payload):
    """Repair the browser receipt only. Never claim a lease, start or dispatch here."""
    from nico import declared_python_policy_v2 as policy
    from nico.self_serve_candidate.ordinary_intake import OrdinaryIntakeDenied

    selected = policy._ADOPTED
    run_id = verified.binding.run_id
    if selected is None or selected.run.run_id != run_id:
        return False
    from nico.controlled_start_receipt_v2 import require_committed_start

    try:
        _require(type(selected) is policy.Adoption and selected.intake_store is service._store
                 and verified.pilot is False)
        hold = policy._hold(selected)
        # Rebuild the *original* reservation hash including the release pins.
        # Browser input cannot supply those pins or the committed start grant.
        prepared = _prepare(payload, verified, hold.pins)
        _require(_binding(prepared) == hold)
        row = service.load_public_intake(run_id)
        _require(row and row["status"] == "accepted" and row["attempt_count"] == 1
                 and row["request_sha256"] == hold.request_sha256
                 and row["accepted_commit_sha"] == hold.commit_sha
                 and row["payload"]["requester_binding"] == verified.fields())
        approval = Approval(hold, selected.decision_sha256, selected.deployed_commit_sha,
                            selected.deployed_tree_sha, selected.expires_at)
        start = row["payload"]["_v2_start"]
        # The start grant is historical. Its expiry must be recorded, but
        # recovery neither renews the grant nor authorizes another start.
        expiry = datetime.fromisoformat(start["expires_at"])
        _require(expiry.tzinfo is not None and _digest(start["grant_id"])
                 and _digest(start["qualification_receipt"]))
        expected = _accepted_payload(prepared, approval, start["grant_id"], expiry,
                                     start["qualification_receipt"])
        _require(_public_intake_payload_json(row["payload"]) == _public_intake_payload_json(expected))
        # Every controlled start creates its history commitment atomically.
        # Never initialize a missing commitment while recovering a receipt.
        record = service.load_capture_diagnostics_record(run_id)
        _require(record["identity"]["commit_sha"] == hold.commit_sha
                 and all(record["identity"][key] == prepared[key] for key in (
                     "run_id", "evidence_ledger_id", "repository", "customer_id",
                     "project_id", "assessment_depth", "report_language")))
        # Includes the signed decision, qualification, deployed revision and
        # committed approval. A missing or stale record must never fall through.
        policy.current(selected)
        require_committed_start(selected, approval, start)
    except (ComprehensiveRunConflict, KeyError, TypeError, ValueError, AttributeError):
        raise OrdinaryIntakeDenied("controlled_intake_unverified") from None
    return True


@dataclass(frozen=True, slots=True, repr=False)
class ControlledIntake:
    service: ComprehensiveRunService
    verify: Verifier | None = None
    requester: Requester | None = None
    pair: tuple = ()

    def reserve_intent(self, intake, *, pins: Pins) -> Hold:
        """Private operator entry for the existing verified, consented form."""
        from nico.self_serve_candidate.ordinary_intake import compose_requester_intent
        from nico.self_serve_candidate.pending_intake import PendingIntake

        _require(type(self.requester) is Requester and type(intake) is PendingIntake)
        request = self.requester.verified
        verified, payload = compose_requester_intent(
            request.binding.run_id, request.authority, request.source_commit, intake)
        _require(verified == request and payload["run_id"] == request.binding.run_id)
        del payload["run_id"]
        return self.reserve(payload, pins=pins)

    def reserve(self, payload: dict, *, pins: Pins) -> Hold:
        """Reserve the verified requester intent without a lease, snapshot or run."""
        from nico import declared_python_policy_v2 as policy

        _require(self.verify is policy.verify_hold and type(self.requester) is Requester
                 and type(pins) is Pins and type(payload) is dict
                 and not {"run_id", "evidence_ledger_id", _FIELD, "requester_binding",
                          "commit_sha", "snapshot_commit_sha"}.intersection(payload)
                 and _digest(payload.get("expected_commit_sha"), 40))
        verified = self.requester.check()
        actor = verified.authority
        customer = f"github-user-{actor.actor_id}"
        _require(payload["repository"] == verified.repository == "BoneManTGRM/NICO"
                 and payload["expected_commit_sha"] == verified.source_commit
                 and payload.get("customer_id") == customer
                 and payload.get("project_id") == f"github-repository-{actor.repository_id}"
                 and payload.get("authorized_by", customer) == customer)
        prepared = _prepare({**payload, "run_id": verified.binding.run_id, "authorized_by": customer},
                            verified, pins)
        hold = _binding(prepared)
        encoded = _public_intake_payload_json(prepared)
        _require(len(encoded.encode()) <= MAX_PUBLIC_INTAKE_RESERVATION_BYTES)
        store = self.service._store
        p = store.placeholder
        with store._connection() as connection:
            cursor = connection.cursor()
            require_transaction(connection, cursor, p)
            # SQLite serializes writes on INSERT. Exclude a concurrent direct
            # create on Postgres too, including a collision with a legacy ID.
            if p == "%s":
                cursor.execute("LOCK TABLE nico_comprehensive_runs IN SHARE ROW EXCLUSIVE MODE")
            cursor.execute(f"""
                INSERT INTO nico_comprehensive_intake_reservations
                    (run_id, request_sha256, status, lease_id, lease_until_epoch,
                     attempt_count, failure_code, failure_retryable, accepted_commit_sha,
                     updated_at, payload)
                VALUES ({','.join([p] * 11)}) ON CONFLICT (run_id) DO NOTHING
                """, (hold.run_id, hold.request_sha256, "held", "", 0, 0, "", False, "",
                      datetime.now(UTC).isoformat(), encoded))
            if cursor.rowcount != 1:
                cursor.execute(f"""
                    SELECT payload FROM nico_comprehensive_intake_reservations
                    WHERE run_id={p} AND request_sha256={p} AND status='held'
                    """, (hold.run_id, hold.request_sha256))
                row = cursor.fetchone()
                _require(row and _binding(_decode_json_object_payload(row[0])) == hold)
            cursor.execute(f"SELECT 1 FROM nico_comprehensive_runs "
                           f"WHERE run_id={p} OR evidence_ledger_id={p}",
                           (hold.run_id, hold.evidence_ledger_id))
            _require(cursor.fetchone() is None)
            connection.commit()
        return hold

    def start(self, hold: Hold) -> dict:
        """Create the canonical ready record. Existing workers resume it normally."""
        _require(callable(self.verify) and type(hold) is Hold)
        reservation = self.service.load_public_intake(hold.run_id)
        _require(reservation and reservation["status"] == "held"
                 and reservation["request_sha256"] == hold.request_sha256)
        payload = reservation["payload"]
        _require(_binding(payload) == hold and type(self.requester) is Requester)
        _require(self.requester.verified.reservation_payload(payload) == payload)
        return self.service.start(
            run_id=hold.run_id, evidence_ledger_id=hold.evidence_ledger_id,
            repository=hold.repository, customer_id=hold.customer_id, project_id=hold.project_id,
            commit_sha=hold.commit_sha, authorized=True, assessment_depth=payload["assessment_depth"],
            report_language=payload["report_language"], human_evidence=payload["human_evidence"],
            engagement_metadata=payload["engagement_metadata"], repository_provider="github",
            provider_access_mode="anonymous_public", provider_credential_used=False,
            _controlled_start=_Start(hold, self.verify, self.pair, self.requester),
        )


@dataclass(frozen=True, slots=True, repr=False)
class _Start:
    hold: Hold
    verify: Verifier
    pair: tuple
    requester: Requester


def commit_start(cursor, p, identity, start, store):
    """Last transaction step. The uncommitted INSERT serializes competing starts."""
    run = identity["run_id"]
    table = "nico_comprehensive_intake_reservations"
    # Direct run creation can supply an independent ledger, unlike intake.
    ledger = identity["evidence_ledger_id"]
    if ledger.startswith("ledger_comprehensive_"):
        owner = "comprun_" + ledger.removeprefix("ledger_comprehensive_")
        if owner != run:
            cursor.execute(f"SELECT status,payload FROM {table} WHERE run_id={p}", (owner,))
            binding = cursor.fetchone()
            _require(not binding or (binding[0] != "held"
                     and _FIELD not in _decode_json_object_payload(binding[1])))
    where = f"run_id={p} AND status='held'"
    cursor.execute(f"SELECT request_sha256,payload,status FROM {table} WHERE run_id={p}", (run,))
    row = cursor.fetchone()
    if row is None or row[2] != "held":
        # A compacted controlled reservation still owns the run ID even
        # when the canonical run is missing. Direct creation cannot repair it.
        _require(start is None and (row is None or _FIELD not in _decode_json_object_payload(row[1])))
        return
    _require(type(start) is _Start and type(start.requester) is Requester)
    payload = _decode_json_object_payload(row[1])
    hold = _binding(payload)
    _require(hold == start.hold and hold.request_sha256 == row[0]
             and all(identity[k] == payload[k] for k in (
                 "run_id", "evidence_ledger_id", "repository", "customer_id",
                 "project_id", "assessment_depth", "report_language"))
             and identity["commit_sha"] == hold.commit_sha)
    from nico import declared_python_policy_v2 as policy

    # A caller-provided callback, even one producing well-formed bytes, is
    # insufficient. Admission is reserved for the installed policy verifier.
    _require(start.verify is policy.verify_hold)
    approval = start.verify(hold, store=store)
    _require(type(approval) is Approval and approval.hold == hold
             and approval.live_commit == hold.pins.deployment_commit
             and approval.live_tree == hold.pins.deployment_tree
             and _digest(approval.decision_sha256)
             and type(approval.expires_at) is datetime and approval.expires_at.tzinfo is UTC
             and datetime.now(UTC) < approval.expires_at)
    _require(start.requester.check().reservation_payload(payload) == payload)
    with _commission(cursor, store, start.pair, approval) as (grant, expiry, receipt):
        terminal = _accepted_payload(payload, approval, grant, expiry, receipt)
        cursor.execute(f"""
            UPDATE {table}
            SET status='accepted', accepted_commit_sha={p}, attempt_count=1, payload={p}, updated_at={p}
            WHERE {where} AND request_sha256={p} AND lease_id='' AND lease_until_epoch=0
              AND attempt_count=0 AND accepted_commit_sha=''
            """, (hold.commit_sha, _public_intake_payload_json(terminal), datetime.now(UTC).isoformat(),
                  run, hold.request_sha256))
        # Save the count before the authority recheck reuses this cursor.
        updated = cursor.rowcount == 1
    # The final standing and continuity rechecks can themselves wait.
    _require(updated and datetime.now(UTC) < min(approval.expires_at, expiry))
