"""Private administrator diagnostic. No intake, grant, installation or recovery.

Only the detached release may supply the authenticated production references
below. Their commitments must already be pinned independently in the adapter.
The inventory receipt covers exclusive routing, installation and durability.
The authorization receipt covers the deployed verifier, guarded opener,
withdrawal authority, standing and separation of duties. Never learn a pin
from the running service. A snapshot cannot authorize an opening or a retry.
"""
from dataclasses import dataclass
from datetime import UTC, datetime
import re
from secrets import token_hex
from uuid import UUID

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico import declared_python_release_v2 as release
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_qualification_custody_v2 as custody
from scripts import ordinary_reviewer_operator_v1 as operator
from scripts import ordinary_reviewer_sessions_v1 as review


@dataclass(frozen=True, slots=True, repr=False)
class ProductionReferences:
    binding: custody.Binding
    observed_at: str
    expires_at: str
    railway_service_uuid: str
    libpq_service: str
    restore_generation_sha256: str
    database_oid: int
    schema_oid: int
    writer: str
    archive_owner: str
    installation_receipt_sha256: str
    verifier_principal: str
    authority_receipt_sha256: str


_REFERENCES: ProductionReferences | None = None


def _references(ref, pin):
    host = review._INSTANCE
    trusted = pin.host_release
    require(type(host) is review._Host and host.release is trusted
            and host.natural_profile is None and host.handoff is None
            and getattr(host.app.state, "ordinary_origin_handoff", None) is None
            and ref.binding is pin and pin is custody._pin())
    host._check()
    require(trusted.owner.principal == pin.natural_principal == "github:235159333"
            and trusted.reviewer.principal != trusted.owner.principal
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", ref.libpq_service)
            and all(type(name) is str and name and name.strip() == name
                    for name in (ref.writer, ref.archive_owner, ref.verifier_principal))
            and ref.writer != ref.archive_owner
            and all(type(oid) is int and oid > 0 for oid in (ref.database_oid, ref.schema_oid))
            and all(c.identifier(digest) for digest in (ref.restore_generation_sha256,
                    ref.installation_receipt_sha256, ref.authority_receipt_sha256)))
    service = UUID(ref.railway_service_uuid)
    require(service.int and str(service) == ref.railway_service_uuid
            and c.utc(ref.observed_at) <= datetime.now(UTC) < c.utc(ref.expires_at))
    separate = (pin.opener_principal, ref.verifier_principal, trusted.issuer)
    require(len(set(separate)) == len(separate)
            and not set(separate).intersection((trusted.owner.principal, trusted.reviewer.principal,
                pin.freeze_principal, pin.release_principal, pin.acceptance_principal)))

    inventory = ["nico.qualification.production.v1", ref.observed_at, ref.expires_at,
                 ref.railway_service_uuid, ref.libpq_service, ref.restore_generation_sha256,
                 pin.database, ref.database_oid, ref.writer, pin.writer_oid,
                 ref.archive_owner, pin.owner_oid, ref.schema_oid, pin.opening_oid,
                 pin.result_oid, ref.installation_receipt_sha256]
    require(c.digest(c.encode(inventory)) == pin.inventory_sha256)
    authorization = ["nico.qualification.authority.v1", release.ROOT, release.PLAN,
                     pin.inventory_sha256, trusted.redirect, review._binding(trusted, "owner"),
                     review._binding(trusted, "reviewer"), pin.natural_principal,
                     pin.freeze_principal, pin.release_principal, pin.acceptance_principal,
                     ref.verifier_principal, pin.opener_principal, ref.authority_receipt_sha256]
    require(c.digest(c.encode(authorization)) == pin.authorization_sha256)
    return host


def _primary(cur, ref, pin):
    # Require the service on the actual private host connection. Never open
    # a second connection to demonstrate the routing of the first.
    info = cur.connection.info
    require(info.ssl_in_use and info.get_parameters().get("service") == ref.libpq_service)
    cur.execute("SET LOCAL statement_timeout = '3s'")
    cur.execute("SET LOCAL lock_timeout = '500ms'")
    cur.execute("SET LOCAL search_path = pg_catalog")
    cur.execute("""SELECT d.oid, n.oid, w.rolname::text, o.rolname::text
                   FROM pg_database d, pg_namespace n, pg_roles w, pg_roles o
                   WHERE d.datname=current_database() AND n.nspname='nico_qualification_private_v2'
                     AND o.oid=n.nspowner AND w.rolname=current_user AND w.rolcanlogin
                     AND NOT (w.rolcreatedb OR w.rolreplication OR w.oid=d.datdba)
                     AND NOT has_database_privilege(d.oid,'CREATE,TEMPORARY')
                     AND NOT has_schema_privilege(n.oid,'CREATE')
                     AND current_setting('transaction_read_only')='on'
                     AND current_setting('synchronous_commit') IN ('on','remote_apply')
                     AND current_setting('fsync')='on'""")
    require(cur.fetchall() == [(ref.database_oid, ref.schema_oid, ref.writer, ref.archive_owner)])
    custody._storage(cur, pin)


def _history(ref, pin):
    """Require a fresh authenticated observation from outside the restore domain.

    The existing authority must have a separate read-only inspect_history
    operation attesting the current primary, generation and complete matching
    claims and withdrawals under this lock. No fallback to reconcile_history.
    Missing, ambiguous, stale or forked history must never issue this event.
    """
    start = datetime.now(UTC)
    request = c.encode(["nico.qualification.inspect.v1", token_hex(32), release.ROOT,
                        pin.inventory_sha256, pin.authorization_sha256, ref.restore_generation_sha256,
                        q.SOURCE_COMMITMENT, q.ORACLE_COMMITMENT])
    observe = getattr(pin.authority, "inspect_history", None)
    require(callable(observe) and observe != pin.authority.reconcile_history)
    raw = observe(request=request)
    require(type(raw) is bytes and 0 < len(raw) <= 262144)
    event = pin.authority.authenticate(raw)
    require(type(event) is q.VerifiedEvent and event.principal == pin.opener_principal
            and type(event.recorded_at) is datetime and event.recorded_at.tzinfo is UTC)
    claims = event.claims
    require(type(claims) is dict and set(claims) == {
        "purpose", "request_sha256", "claims_sha256", "withdrawals_sha256", "expires_at"}
        and claims["purpose"] == "nico.qualification.inspect.v1"
        and claims["request_sha256"] == c.digest(request)
        and c.identifier(claims["claims_sha256"]) and c.identifier(claims["withdrawals_sha256"])
        and start <= event.recorded_at <= datetime.now(UTC) < c.utc(claims["expires_at"]))
    return c.utc(claims["expires_at"])


def readiness():
    """Return one fixed prerequisite code. Never expose as a route or decision."""
    ref = _REFERENCES
    if type(ref) is not ProductionReferences:
        return "production_references_required"
    reason = "private_release_unverified"
    try:
        pin = custody._pin()
        host = _references(ref, pin)
        reason = "production_archive_unverified"
        with db.locked(host.store, maintenance=True, read_only=True) as cur:
            _primary(cur, ref, pin)
            reason = "private_roles_unverified"
            cur.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
            require(operator._role_status(cur, pin.host_release) == "verified")
            reason = "restore_history_unverified"
            expires = _history(ref, pin)
            reason = "private_snapshot_unverified"
            require(_references(ref, pin) is host and ref is _REFERENCES)
            cur.execute("SELECT 1")
            require(cur.fetchone() == (1,))
        require(datetime.now(UTC) < min(expires, c.utc(ref.expires_at)))
        return "private_snapshot_verified"
    except Exception:
        return reason
