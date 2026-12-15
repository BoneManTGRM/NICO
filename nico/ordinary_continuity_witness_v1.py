"""Private server observations for the NICO specialist pin. Never a grant.

The specialist POST is observable here. A browser redirect, individual actor
or reason for a lease interruption cannot be inferred from that POST.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

FIELD = "_nico_pinned_intake_v1"
REPOSITORY = "bonemantgrm/nico"
INTAKE = "/assessment/comprehensive-intake"
SPECIALISTS = ("nico_comprehensive_operator", "sara_comprehensive_operator")


def _specialist(request):
    from nico.specialist_access_v1 import SPECIALIST_SCOPE

    scope = getattr(request, "scope", {})
    authority = (scope.get("state") or {}).get("nico_specialist_authority")
    if ("nico.verified_ordinary_request" not in scope and type(authority) is dict
            and authority.get("scope") == SPECIALIST_SCOPE
            and authority.get("authority") in SPECIALISTS):
        return authority["authority"]
    return None


def admission(request, prepared, explicit_pin):
    """Only the authenticated, first-class pinned POST can open a witness."""
    scope = getattr(request, "scope", {})
    role = _specialist(request)
    if (not role or scope.get("method") != "POST" or scope.get("path") != INTAKE
            or prepared.get("provider") != "github"
            or prepared.get("requested_access_mode") != "anonymous_public"
            or prepared["repository"].lower() != REPOSITORY
            or type(explicit_pin) is not str
            or explicit_pin.strip().lower() != prepared["expected_commit_sha"]):
        return None
    return {"run_id": prepared["run_id"], "ledger": prepared["evidence_ledger_id"],
            "pin": prepared["expected_commit_sha"], "role": role}


@dataclass(frozen=True, slots=True, repr=False)
class _Start:
    run_id: str
    request_sha256: str
    lease: str
    method: str
    role: str | None


_starting = ContextVar("_nico_pinned_start", default=None)


def _method(request, run_id):
    scope = getattr(request, "scope", {})
    if scope.get("method") == "POST" and scope.get("path") == INTAKE:
        return "POST"
    if scope.get("method") == "GET" and scope.get("path") == f"/assessment/comprehensive-run/{run_id}":
        return "GET"
    return None


@contextmanager
def starting(request, reservation):
    """Limit creation evidence to the actual leased start, not a matching ID."""
    marker = None
    if reservation.get(FIELD) is True and reservation.get("lease_owner") is True:
        run_id = reservation["run_id"]
        method = _method(request, run_id)
        if method:
            marker = _Start(run_id, reservation["request_sha256"], reservation["lease_id"],
                            method, _specialist(request))
    token = _starting.set(marker)
    try:
        yield
    finally:
        _starting.reset(token)


def current_start():
    return _starting.get()


def completion(request, reservation, *, reused):
    if reservation.get(FIELD) is not True:
        return {}
    return {"observed_completion": {"role": _specialist(request),
                                    "method": _method(request, reservation["run_id"]), "reused": reused}}
