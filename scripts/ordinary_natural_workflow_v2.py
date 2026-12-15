"""In-process natural-source workflow. Neither an HTTP endpoint nor a trust provider."""
from dataclasses import dataclass, field
import os

from nico import declared_python_comparison_v2 as c
from nico import declared_python_release_v2 as release
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_natural_custody_v2 as custody
from scripts import ordinary_natural_passkey_v2 as keys
from scripts import ordinary_reviewer_operator_v1 as operator
from scripts import ordinary_reviewer_sessions_v1 as review
from scripts.ordinary_reviewer_ingress_v1 import ingress_status


CONSENT = "private_owner_consent_required"
RECOVER = "reverify_archived_original"
READY = "ready_for_separate_signed_freeze"


@dataclass(frozen=True, slots=True)
class Progress:
    next_required: str
    # Only the authenticated operator pair may receive the derived commitment.
    recording_scope: str | None = field(default=None, repr=False)

    @property
    def freeze_ready(self):
        return self.next_required == READY


def precheck(app):
    """Return one fixed code. No role writes, challenge, grant, original bytes or session lookup."""
    missing = "private_release_binding_required"
    try:
        trusted = review._RELEASE
        require(type(trusted) is review.Release and trusted.controlled_release_root == release.ROOT
                and os.getenv(review.enrollment._ENABLED) == "1")
        missing = "exact_private_owner_required"
        require(trusted.owner.principal == "github:235159333" and trusted.owner.github_id == 235159333)
        missing = "standalone_natural_source_profile_required"
        profile = keys.standalone_profile(app)
        require(keys._private_signing(profile) and profile.principal == trusted.owner.principal)
        missing = "approved_private_https_origin_required"
        require(profile.permanent_https_origin
                and trusted.redirect == profile.permanent_https_origin + "/internal/ordinary-review/github-callback")
        missing = "exact_passkey_domain_required"
        keys._private_origin(profile)
        missing = "private_ingress_release_unverified"
        status = ingress_status(trusted.redirect)
        if status != "verified":
            return status
        missing = "release_owned_natural_verifier_required"
        require(custody.q._CUSTODY is custody.VERIFIER)
        missing = "historical_capture_and_witness_required"
        require(c.digest(c.encode(custody._facts(profile))) == custody._CUSTODIAN_SCOPE)
        missing = "protected_role_store_unverified"
        store = review.enrollment._store(app)
        with db.locked(store, maintenance=True, read_only=True) as cur:
            cur.execute("SET LOCAL lock_timeout = '500ms'")
            status = operator._role_status(cur, trusted)
            if status != "verified":
                return status
            missing = "private_archive_permissions_required"
            keys._storage(cur)
            missing = "verified_import_receipt_required"
            cur.execute("""SELECT h.position_index, h.head, i.previous, i.consumed_at IS NOT NULL, a.scope_sha256
                           FROM nico_review_heads h JOIN nico_review_decisions d ON d.root=h.root
                           LEFT JOIN nico_review_natural_intent i ON i.root=h.root
                           LEFT JOIN nico_review_natural_original a ON a.operation=i.operation
                           WHERE h.root=%s AND d.previous=h.root AND d.receipt=%s AND d.phase=%s
                             AND NOT d.claim AND d.recorded_at <= clock_timestamp()""",
                        (release.ROOT, custody._PREVIOUS, release.STEPS[0]))
            (position, head, previous, spent, scope), = cur.fetchall()
            missing = "natural_predecessor_or_archive_inconsistent"
            require(previous in (None, custody._PREVIOUS))
            require((position == 1 and head == custody._PREVIOUS) or
                    (position == 2 and spent and head == scope))
            require((spent and c.identifier(scope)) or (not spent and scope is None))
            missing = "verified_passkey_enrollment_required"
            cur.execute("SELECT 1 FROM nico_review_natural_candidate WHERE root=%s", (release.ROOT,))
            require(cur.fetchone() == (1,) and cur.fetchone() is None)
            missing = "approved_enrollment_fingerprint_required"
            require(c.identifier(profile.candidate_sha256))
            missing = "current_unwithdrawn_enrollment_required"
            require(keys._candidate(cur, profile)[0] == profile.candidate_sha256)
            missing = "detached_owner_signing_approval_required"
            require(type(profile.owner_signature) is bytes and len(profile.owner_signature) == 64)
            missing = "detached_reviewer_signing_approval_required"
            require(type(profile.reviewer_signature) is bytes and len(profile.reviewer_signature) == 64)
            missing = "authenticated_natural_source_signing_grant_required"
            gid = keys._signed_grant(profile)
            missing = "current_unwithdrawn_natural_source_grant_required"
            keys._current(cur, profile, gid)
        return RECOVER if spent else CONSENT
    except Exception:
        return missing


def live(host, pin):
    """Only the isolated mount, with a current retention sweep, can take action."""
    browser = host.app.state.ordinary_review_browser
    require(host.private_retention is not None and host.private_retention.ready()
            and browser.host is host and not browser._stopped and browser.natural is pin.archive
            and custody._passkey(pin) and pin.archive.profile is host.natural_profile
            and pin.archive.origin == keys._private_origin(host.natural_profile))


def advance(app):
    """Resume from durable evidence on the private operator thread. Never enroll or authorize."""
    status = precheck(app)
    if status not in (CONSENT, RECOVER):
        return Progress(status)
    missing = "live_private_consent_mount_required"
    try:
        host, pin = custody._bound()
        require(host.app is app)
        live(host, pin)
        if status == CONSENT:
            return Progress(CONSENT)
        missing = "current_owner_and_reviewer_sessions_required"
        host._pair()
        missing = "authenticated_archived_original_required"
        pair, events = custody._pending(host, pin)
        purpose, scope = release.grant_scope(custody._PHASE, events)
        missing = "current_exact_operator_recording_grant_required"
        with db.locked(host.store) as cur:
            try:
                grant_id, expiry = db.exact(cur, pair, purpose, scope)
            except PermissionError as error:
                if error.args == ("private_review_exact_grant_missing",):
                    # Expired and revoked grants still occupy the unique slot
                    # for this session pair. Never invite a duplicate issuance.
                    cur.execute("""SELECT 1 FROM nico_review_grants
                                   WHERE owner_id=%s AND reviewer_id=%s
                                     AND purpose=%s AND scope_sha256=%s""",
                                (pair[0].session_id, pair[1].session_id, purpose, scope))
                    if cur.fetchone() is not None:
                        return Progress("fresh_operator_sessions_required")
                    return Progress(missing, scope)
                if error.args == ("private_review_grant_expired",):
                    return Progress("fresh_operator_sessions_required")
                return Progress("current_owner_and_reviewer_sessions_required")
            require(review._grant(pair, purpose, scope, expiry).grant_id == grant_id)
        # A preflight read confers no authority. The transition reacquires standing
        # and the exact grant, reauthenticates the bytes and commits once under lock.
        missing = "verified_natural_recording_required"
        live(host, pin)
        result = release.transition(host.store, pair, pin.packet, phase=custody._PHASE, events=events)
        require(result == release.Transition(custody._PHASE, scope, release.NEXT[2]))
        return Progress(READY)
    except Exception:
        return Progress(missing)
