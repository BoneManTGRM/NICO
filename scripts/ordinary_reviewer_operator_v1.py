"""In-process operations on the existing private Ordinary host. No CLI secrets."""
import os

from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_reviewer_enrollment_v1 as enrollment
from scripts import ordinary_reviewer_sessions_v1 as sessions
from scripts.ordinary_reviewer_identity_v1 import _client_id
from scripts.ordinary_reviewer_ingress_v1 import ingress_status


def _role_status(cur, release):
    cur.execute("SELECT slot,binding,withdrawn FROM nico_review_roles")
    rows = cur.fetchall()
    for slot in sessions._SLOTS:
        matches = [(binding, withdrawn) for name, binding, withdrawn in rows if name == slot]
        if not matches:
            return "private_review_" + slot + "_enrollment_required"
        if len(matches) != 1:
            return "private_review_" + slot + "_ambiguous"
        binding, withdrawn = matches[0]
        if withdrawn is not False:
            return "private_review_" + slot + "_withdrawn"
        if binding != sessions._binding(release, slot):
            return "private_review_" + slot + "_binding_changed"
    return "verified"


def _storage(app, release):
    """Read only schema and the two existing role commitments. No case or token reads."""
    reason = "private_review_postgres_unverified"
    try:
        store = enrollment._store(app)
        with db.locked(store, maintenance=True, read_only=True) as cur:
            cur.execute("SET LOCAL lock_timeout = '500ms'")
            for table, statement in sessions._SCHEMA_PROBES.items():
                reason = "private_review_" + table + "_schema_required"
                cur.execute(statement)
            reason = "private_review_roles_schema_required"
            return _role_status(cur, release)
    except Exception:
        return reason


def operator_preflight(app, *, include_study_source=False):
    """Report release gaps without signing, opening a case, migrating or enrolling."""
    status = _access_preflight(app)
    if not include_study_source:
        return status
    # A missing study cannot block private login. Operators can diagnose
    # both in advance, without opening a host or accepting any signed input.
    from nico import ordinary_architecture_custody_v1 as intake
    from scripts import ordinary_architecture_review as review

    binding = intake._STUDY
    if type(binding) is not intake.SignedPlan:
        status += ("architecture_study_plan_unconfigured",)
        for directory, reason in (("reviewer", "reviewer_missing"), ("snapshot.git", "snapshot_missing")):
            if not (review._STUDY_SOURCE / directory).is_dir():
                status += ("architecture_study_" + reason,)
        return status
    try:
        review._study_source(binding.plan.commit, binding.plan.tree)
    except review.SourceError as exc:
        return (*status, exc.reason)
    except Exception:
        return (*status, "architecture_study_plan_unverified")
    return (*status, "architecture_study_source_matches_plan")


def _access_preflight(app):
    release = sessions._RELEASE
    issues = []
    if os.getenv(enrollment._ENABLED) != "1":
        issues.append("private_review_disabled")
    if (os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") != "0"
            or os.getenv("NICO_FINAL_REPORT_ISOLATED_CHILD") == "1"):
        issues.append("private_review_host_ineligible")
    if type(release) is not sessions.Release:
        return (*issues, "private_review_named_release_required", "private_review_restricted_signer_required",
                "private_ingress_release_unverified")
    if not sessions._session_signing_ready():
        issues.append("private_review_specialist_signing_or_separation_unavailable")
    if not callable(release.sign):
        issues.append("private_review_restricted_signer_required")
    status = ingress_status(release.redirect)
    if status != "verified":
        issues.append(status)
    if os.getenv(enrollment._ENABLED) != "1":
        return tuple(issues)
    try:
        _client_id(release.redirect)
    except Exception:
        issues.append("private_review_github_app_unavailable")
    try:
        enrollment.host_standing_reader(issuer=release.issuer, verification_key=release.issuer_key)
    except Exception:
        issues.append("private_review_standing_verifier_unavailable")
    for slot in sessions._SLOTS:
        try:
            authority = getattr(release, slot).authority
            allowed, operator = enrollment.require_comprehensive_operator(sessions._configured_credential(authority))
            require(allowed and operator.get("scope") == "comprehensive_review_and_delivery"
                    and operator.get("authority") == authority)
        except Exception:
            issues.append("private_review_" + slot + "_permission_unavailable")
    storage = _storage(app, release)
    if storage != "verified":
        issues.append(storage)
    standalone = getattr(app.state, "ordinary_origin_handoff", None) is None
    if standalone:
        from scripts.ordinary_natural_passkey_v2 import standalone_profile

        if standalone_profile(app) is None:
            issues.append("private_review_protected_origin_unavailable")
    if not issues and release.direct_policy is not None:
        from scripts.ordinary_direct_policy_release_v1 import activation_ready

        if not activation_ready(release):
            issues.append("private_review_direct_policy_or_source_unverified")
    if issues:
        return tuple(issues)
    return ("private_natural_binding_required",) if standalone else ("private_review_live_sign_in_required",)


def _install_natural_only(host):
    """Called under the private host lock before startup, with no requester handoff."""
    from nico.ordinary_reviewer_callback_v1 import CallbackBoundary, PrivateBrowser
    from nico.self_serve_candidate.runtime_mount import _Retention
    from scripts import ordinary_natural_passkey_v2 as passkey

    class PrivateRetention(_Retention):
        # Reuse the existing lifespan sweep. No issuer, report or requester maintenance.
        def prune(self):
            host.prune()

    app = host.app
    profile = passkey.standalone_profile(app)
    require(profile is not None and profile is host.natural_profile
            and _access_preflight(app) == ("private_natural_binding_required",)
            and getattr(app.state, "ordinary_review_browser", None) is None
            and getattr(app.state, "ordinary_review_prune", None) is None
            and passkey.custody._BINDING is None)
    host._check()
    browser = PrivateBrowser(host)
    app.state.ordinary_review_browser = browser
    try:
        # install_if_bound checks the protected profile, signatures, private
        # store and revocations before exposing either browser ceremony.
        status = passkey.install_if_bound(app)
        require(browser.natural is not None and browser.natural.profile is profile)
        host.private_retention = PrivateRetention(host.pending, None)
        host.private_retention.attach(app)
        app.add_middleware(CallbackBoundary, browser=browser)
        app.state.ordinary_natural_status = status
    except Exception:
        browser.stop()
        app.state.ordinary_review_browser = None
        passkey.custody._BINDING = None
        raise


def install_private_review(app):
    """Last middleware installed before startup. Nothing is mounted on failed admission."""
    status = operator_preflight(app)
    if status == ("private_natural_binding_required",):
        from scripts.ordinary_natural_passkey_v2 import _private_signing, standalone_profile

        profile = standalone_profile(app)
        require(profile is not None)
        if _private_signing(profile):
            from scripts import ordinary_natural_workflow_v2 as workflow

            prerequisite = workflow.precheck(app)
            if prerequisite not in (workflow.CONSENT, workflow.RECOVER):
                return (prerequisite,)
        sessions.open_private_review(app, natural_profile=profile)
        return ("private_natural_only", app.state.ordinary_natural_status)
    if status != ("private_review_live_sign_in_required",):
        return status
    from nico.ordinary_reviewer_callback_v1 import CallbackBoundary, PrivateBrowser

    host = sessions.open_private_review(app)
    host._check()
    require(getattr(app.state, "ordinary_review_browser", None) is None)
    browser = PrivateBrowser(host)
    app.add_middleware(CallbackBoundary, browser=browser)
    app.state.ordinary_review_browser = browser
    try:
        from nico import ordinary_architecture_custody_v1 as intake

        app.state.ordinary_architecture_study = intake.open_study(host)
    except Exception:
        app.state.ordinary_architecture_study = "architecture_study_binding_unavailable"
    try:
        from scripts.ordinary_natural_passkey_v2 import install_if_bound

        app.state.ordinary_natural_status = install_if_bound(app)
    except Exception:
        app.state.ordinary_natural_status = "private_natural_custody_unavailable"
    return status


@sessions._private("private_review_shutdown_unconfirmed")
def withdraw_private_review(app):
    """Deny only. Operates even after disabling ingress or losing signing authority."""
    host = sessions._INSTANCE
    require(host is not None and host.app is app)
    browser = getattr(app.state, "ordinary_review_browser", None)
    if browser is not None:
        browser.stop()
    with host._changes:
        with db.locked(host.store) as cur:
            for slot in sessions._SLOTS:
                db.end(cur, slot, withdraw=True)
            sessions._invalidate_mount()
        host._logins.clear()
    # A failure to clean OAuth state must never undo revocation.
    with host.pending._transaction() as cur:
        cur.execute("DELETE FROM nico_self_serve_oauth_pending WHERE redirect_uri=%s",
                    (host.release.redirect,))


def prepare_local_scan_policy_release(*, release, envelope, approval):
    """Explicit private operator action; does not mutate the active release."""
    from scripts.ordinary_direct_policy_release_v1 import prepare_review_release

    return prepare_review_release(release=release, envelope=envelope, approval=approval)
