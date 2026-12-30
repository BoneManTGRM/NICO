from __future__ import annotations

import hmac
import logging
import os
import re
import time
from typing import Any

from starlette._utils import get_route_path
from starlette.requests import Request
from starlette.responses import JSONResponse

from nico.admin_security import require_comprehensive_operator

from nico.comprehensive_approved_lifecycle_consistency_v1 import (
    install_approved_lifecycle_consistency,
)
from nico.comprehensive_release_provenance_v1 import (
    comprehensive_release_provenance,
    install_comprehensive_release_provenance,
)

# Managed startup can invoke Uvicorn without the Docker command's flags.
# Both loggers format raw HTTP fields, including on a rejected callback.
# Keep lifecycle, error, and bounded operational health signals enabled.
logging.getLogger("uvicorn.access").disabled = True
logging.getLogger("uvicorn.asgi").disabled = True

# Install deterministic report boundaries before the established production
# bootstrap imports and captures report builders.
APPROVED_LIFECYCLE_CONSISTENCY = install_approved_lifecycle_consistency()
RELEASE_PROVENANCE = install_comprehensive_release_provenance()

from nico.api.same_run_locale_report_bootstrap import app as production_app  # noqa: E402
from nico.specialist_access_v1 import (  # noqa: E402
    SESSION_SIGNING_SECRET_ENV,
    SPECIALIST_SCOPE,
    issue_specialist_session,
    validate_specialist_session,
    install_specialist_access,
)
from nico.specialist_review_session_bridge_v1 import (  # noqa: E402
    install_specialist_review_session_bridge,
)

from nico.comprehensive_scanner_inventory_v1 import (
    install_comprehensive_scanner_inventory,
)
from nico.comprehensive_scanner_checkout_recovery_v1 import install_scanner_checkout_recovery

SPECIALIST_READINESS_ROUTE = "/diagnostics/specialist-readiness"
app = production_app

# Keep the compatibility modules for stored evidence and internal composition.
# Deny standalone creation before body parsing, inside specialist authentication.
_RETIRED_START = re.compile(
    r"/assessment/(?:github|express-run|mid|mid-run|full-run"
    r"|(?:mid|full)-run/[^/]+/status"
    r"|mid-run/[^/]+/(?:report/draft|approval/request)"
    r"|mid-run/approval/[^/]+/[^/]+)"
    r"|/operations/recovery/assessment/[^/]+/resume"
    r"|/operations/final-review/\s*(?i:express)\s*/[^/]+/[^/]+"
)


@app.middleware("http")
async def comprehensive_only(request: Request, call_next):
    path = get_route_path(request.scope).rstrip("/")
    if (path == "/service-catalog" or path.startswith("/service-catalog/")
            or (request.method == "POST" and _RETIRED_START.fullmatch(path))):
        return JSONResponse({"detail": {"code": "retired_assessment_product"}}, status_code=410)
    return await call_next(request)


SPECIALIST_ACCESS = install_specialist_access(app)
REVIEW_SESSION_BRIDGE = install_specialist_review_session_bridge(app)
SCANNER_EVIDENCE_INVENTORY = install_comprehensive_scanner_inventory(app)
install_scanner_checkout_recovery(app)
from nico.assessment_worker_api import install_assessment_worker_api  # noqa: E402
install_assessment_worker_api(app)

if APPROVED_LIFECYCLE_CONSISTENCY.get("installed") is not True:
    raise RuntimeError("NICO approved lifecycle consistency binding was not installed")
if RELEASE_PROVENANCE.get("installed") is not True:
    raise RuntimeError("NICO release provenance binding was not installed")
if SPECIALIST_ACCESS.get("installed") is not True:
    raise RuntimeError("NICO specialist access boundary was not installed")
if REVIEW_SESSION_BRIDGE.get("installed") is not True:
    raise RuntimeError("NICO specialist review-session bridge was not installed")


def _route_count(path: str) -> int:
    return sum(1 for route in app.routes if str(getattr(route, "path", "")) == path)


def _configured_credentials() -> dict[str, str]:
    return {
        "admin": os.getenv("NICO_ADMIN_TOKEN", "").strip(),
        "operator": os.getenv("NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "").strip(),
        "legacy_operator": os.getenv("NICO_SARA_OPERATOR_PASSWORD", "").strip(),
        "session_signing": os.getenv(SESSION_SIGNING_SECRET_ENV, "").strip(),
    }


def _distinct_nonempty(values: list[str]) -> bool:
    supplied = [value for value in values if value]
    return all(
        not hmac.compare_digest(left, right)
        for index, left in enumerate(supplied)
        for right in supplied[index + 1 :]
    )


def _positive_authentication_self_test(credentials: dict[str, str]) -> dict[str, bool]:
    """Exercise configured authentication in-process; disclose booleans only."""
    credential_ok = False
    session_ok = False
    try:
        supplied = credentials.get("operator", "")
        allowed, authority = require_comprehensive_operator(supplied)
        credential_ok = bool(supplied and allowed and authority.get("authority") == "nico_comprehensive_operator")
        if credential_ok:
            now = int(time.time())
            token, _ = issue_specialist_session(authority, now=now)
            validated = validate_specialist_session(token, now=now + 1)
            session_ok = bool(validated and validated.get("scope") == SPECIALIST_SCOPE
                              and validated.get("authority") == "nico_comprehensive_operator")
    except Exception:
        # Never return an exception message: it may contain credential material.
        credential_ok = False
        session_ok = False
    return {"operator_credential_self_test": credential_ok,
            "session_round_trip_self_test": session_ok,
            "positive_authentication_verified_server_side": credential_ok and session_ok}


def _readiness_release_provenance() -> dict[str, Any]:
    """Resolve configured frontend pins through a fresh, independent observation."""
    release = comprehensive_release_provenance()

    from nico.report_execution_provenance_e6 import (
        observed_frontend_source,
        observed_native_frontend_source,
        verify_frontend_release,
    )
    from nico.readiness_frontend_observation_v1 import capture_readiness_frontend_release

    expected_sha = str(release.get("frontend_build_commit") or "")
    expected_deployment = str(release.get("frontend_deployment_id") or "")
    # Capture only from the fixed trusted adapters. Caller/config supplied
    # observations and historical report receipts cannot establish readiness.
    observation = capture_readiness_frontend_release(expected_sha, expected_deployment)
    verified = verify_frontend_release(observation, expected_sha, expected_deployment)
    release["frontend_identity_established"] = verified
    release["frontend_runtime_observation"] = observation
    release["frontend_deployment_identity_verified"] = verified
    release["frontend_observed_source_revision"] = observed_frontend_source(observation)
    if verified:
        release["frontend_configured_identity_source"] = release.get("frontend_identity_source")
        release["frontend_identity_source"] = (
            "retained_native_endpoint_claim"
            if observed_native_frontend_source(observation)
            else "retained_native_deployment_id_and_platform_source_mapping"
        )
    return release


def specialist_readiness() -> dict[str, Any]:
    credentials = _configured_credentials()
    self_test = _positive_authentication_self_test(credentials)
    credential_separation = _distinct_nonempty(
        [
            credentials["admin"],
            credentials["operator"],
            credentials["legacy_operator"],
            credentials["session_signing"],
        ]
    )
    release = _readiness_release_provenance()
    runtime = dict(getattr(app.state, "nico_comprehensive_production_runtime", {}) or {})
    runtime_ready = (
        runtime.get("status") == "ready"
        and runtime.get("survives_container_replacement_verified") is True
        and runtime.get("human_review_required") is True
        and runtime.get("client_delivery_allowed") is False
    )
    session_signing_configured = SPECIALIST_ACCESS.get("session_signing_configured") is True
    generic_operator_password_configured = bool(credentials["operator"])
    review_session_bridge_installed = REVIEW_SESSION_BRIDGE.get("installed") is True
    approved_lifecycle_consistency_installed = (
        APPROVED_LIFECYCLE_CONSISTENCY.get("installed") is True
        and APPROVED_LIFECYCLE_CONSISTENCY.get("cross_format_fail_closed") is True
    )
    railway_deployment_id = release.get("railway_deployment_id")
    release_identity_complete = (
        release.get("deployment_identity_established") is True
        and release.get("frontend_identity_established") is True
        and release.get("frontend_deployment_identity_verified") is True
        and release.get("backend_identity_source") == "RAILWAY_GIT_COMMIT_SHA"
        and isinstance(railway_deployment_id, str)
        and railway_deployment_id.strip().casefold() not in {"", "unavailable", "unknown"}
        and release.get("deployment_identity_conflict") is False
        and isinstance(release.get("backend_build_commit"), str)
        and re.fullmatch(r"[0-9a-f]{40}", release["backend_build_commit"]) is not None
        and release.get("frontend_build_commit") == release["backend_build_commit"]
    )
    ready = all(
        (
            SPECIALIST_ACCESS.get("installed") is True,
            SPECIALIST_ACCESS.get("all_assessment_routes_protected") is True,
            SPECIALIST_ACCESS.get("all_report_routes_protected") is True,
            SPECIALIST_ACCESS.get("rate_limiting") is True,
            self_test["positive_authentication_verified_server_side"],
            session_signing_configured,
            generic_operator_password_configured,
            credential_separation,
            review_session_bridge_installed,
            approved_lifecycle_consistency_installed,
            runtime_ready,
            release_identity_complete,
        )
    )
    return {
        "artifact_schema": "nico.specialist_ship_readiness.v1",
        "status": "ready" if ready else "blocked",
        "specialist_access_installed": SPECIALIST_ACCESS.get("installed") is True,
        "authenticated_comprehensive_routes_enforced": SPECIALIST_ACCESS.get("all_assessment_routes_protected") is True,
        "authenticated_report_routes_enforced": SPECIALIST_ACCESS.get("all_report_routes_protected") is True,
        **self_test,
        "signed_review_sessions_enforced": review_session_bridge_installed,
        "approved_lifecycle_consistency_enforced": approved_lifecycle_consistency_installed,
        "operator_password_configured": generic_operator_password_configured,
        "generic_operator_password_configured": generic_operator_password_configured,
        "legacy_operator_password_configured": bool(credentials["legacy_operator"]),
        "specialist_credential_migration_complete": generic_operator_password_configured,
        "session_signing_configured": session_signing_configured,
        "credential_separation_verified": credential_separation,
        "session_cookie_http_only": True,
        "session_cookie_same_site": "strict",
        "rate_limiting_enabled": SPECIALIST_ACCESS.get("rate_limiting") is True,
        "comprehensive_runtime_ready": runtime_ready,
        "durable_storage_verified": runtime.get("survives_container_replacement_verified") is True,
        "release_identity_complete": release_identity_complete,
        "release_provenance": release,
        "human_review_required": True,
        "client_delivery_allowed": False,
        "secrets_exposed": False,
    }


if _route_count(SPECIALIST_READINESS_ROUTE) == 0:
    app.add_api_route(
        SPECIALIST_READINESS_ROUTE,
        specialist_readiness,
        methods=["GET"],
        tags=["diagnostics"],
    )
    app.openapi_schema = None

# A secret-free test import remains possible, but every Comprehensive route still
# fails closed and browser session creation returns 503 until deployment credentials
# establish a signing key. Production verification must prove readiness is true.
app.state.nico_approved_lifecycle_consistency = APPROVED_LIFECYCLE_CONSISTENCY
app.state.nico_release_provenance = RELEASE_PROVENANCE
app.state.nico_specialist_access = SPECIALIST_ACCESS
app.state.nico_specialist_review_session_bridge = REVIEW_SESSION_BRIDGE

__all__ = [
    "app",
    "APPROVED_LIFECYCLE_CONSISTENCY",
    "RELEASE_PROVENANCE",
    "SPECIALIST_ACCESS",
    "REVIEW_SESSION_BRIDGE",
    "SPECIALIST_READINESS_ROUTE",
    "specialist_readiness",
]

# Routes remain unavailable unless explicitly enabled and real-Postgres qualified.
from nico.review_pdf_preparation_api_v1 import install_review_pdf_preparation_api
install_review_pdf_preparation_api(app)

# Requester form recovery is independent of the specialist and assessment routes.
from nico.self_serve_candidate.receiver_runtime import enabled as _generation_enabled
if _generation_enabled():
    from nico.self_serve_candidate.generation_mount import install_observed_requester
else:
    from nico.self_serve_candidate.runtime_mount import install_observed_requester
from nico.self_serve_candidate.requester_origin import requested as _dedicated_requested
if "NICO_ORDINARY_IPC" in os.environ:
    if os.environ["NICO_ORDINARY_IPC"] != "core" or not _generation_enabled() or not _dedicated_requested():
        raise RuntimeError("unapproved core launch")
    from nico.self_serve_candidate.requester_split import bind_core
    app = bind_core(app)
elif _dedicated_requested():
    from nico.self_serve_candidate.requester_gateway import dedicated_requester
    app = dedicated_requester(app, install_observed_requester)
else:
    install_observed_requester(app)

