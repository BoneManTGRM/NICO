"""Private callback admission. No route, signing operation or provider calls.

The reviewed release must independently inventory every managed hop and pin
the digests of its provider assurance and effective configuration, including
all log drains, trace exporters and outbound OAuth client instrumentation.
Verify originals in provider custody.
Never pin traffic samples, OAuth material or a digest supplied by the app.

On the existing private mount, ingress.v1 is two raw Ed25519 signatures
(owner then reviewer) followed by canonical JSON. Each signer independently
checks that the reviewed controls apply to the actual deployment, including
failed requests. Signatures cover _PREFIX + role + NUL + the entire body.
Withdraw the file before any configuration or routing change. A new deployment
requires fresh approval. Neither an HTTP response nor app logging settings
establish the provider's collection policy.

Verify one replica and one worker, exclusive participant access, the actual
Uvicorn invocation and the ASGI scheme source in the provider control plane.
Direct TLS requires proxy header processing off. A terminating proxy must
authenticate the upstream, block direct access, replace forwarded headers
and be the only trusted peer. No request header can select a transport.
"""
from dataclasses import asdict, dataclass
from ipaddress import ip_address
import json
import logging
import os
import re
from time import time
from uuid import UUID

from scripts.ordinary_architecture_review import _encode
from scripts.ordinary_reviewer_publisher_v1 import _directory, _private


@dataclass(frozen=True, slots=True)
class Hop:
    kind: str
    provider: str
    name: str
    assurance_sha256: str
    configuration_sha256: str


# Source-reviewed, ordered and exhaustive, including multiple hops of a kind.
# No configuration flags, request data or evidence file can add a trusted hop.
_HOPS: tuple[Hop, ...] = ()
_KINDS = {"ingress", "proxy", "runtime", "application", "telemetry", "oauth_egress"}
_FILE = "ingress.v1"
_PREFIX = b"nico.ordinary-review.ingress.v1\0"
_MAX_BYTES = 128 * 1024
_CONTROLS = {
    "policy": "excluded_before_collection",
    "access_logging": "disabled",
    "protocol_logs": {"uvicorn.access": "disabled", "uvicorn.asgi": "disabled",
                      "uvicorn.error": "exclude_raw_fields_before_collection",
                      "httpx": "static_endpoint_only", "httpcore": "no_wire_data"},
    "error_coverage": ["tls_rejection", "malformed_request_line", "invalid_headers", "protocol_upgrade",
                       "parser_failure", "asgi_exception", "provider_exception", "connection_failure"],
    "transport": "authenticated_tls_exact_host_and_path",
    "retention_seconds": 0,
    "fields": ["url", "query", "code", "state", "pkce_verifier", "client_secret", "tokens", "cookies", "set_cookie",
               "authorization", "location", "referrer", "request_headers", "response_headers",
               "request_body", "response_body", "error_details", "exception_locals"],
    "sinks": ["access_log", "error_log", "audit_log", "trace", "metrics", "request_capture",
              "exception_report", "redirect_echo", "error_page", "export", "retained_evidence",
              "http_client_log", "http_client_instrumentation"],
    "outcomes": ["success", "redirect", "rejected", "malformed", "exception", "timeout"],
}


def _require(condition):
    if not condition:
        raise PermissionError


def _topology():
    _require(type(_HOPS) is tuple and all(type(hop) is Hop for hop in _HOPS)
             and {hop.kind for hop in _HOPS} == _KINDS
             and len({hop.name.casefold() for hop in _HOPS}) == len(_HOPS))
    for hop in _HOPS:
        _require(all(type(v) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", v)
                     for v in (hop.name, hop.provider))
                 and all(type(v) is str and re.fullmatch(r"[0-9a-f]{64}", v) and v.strip("0")
                         for v in (hop.assurance_sha256, hop.configuration_sha256))
                 and hop.assurance_sha256 != hop.configuration_sha256)


def _deployment():
    # These native values are comparison inputs only. The two independently
    # authenticated approvals must cover the same exact IDs and commit.
    ids = {}
    for field in ("project", "environment", "service", "deployment", "replica"):
        value = os.environ[f"RAILWAY_{field.upper()}_ID"]
        uid = UUID(value)
        _require(str(uid) == value and uid.int != 0)
        ids[field] = value
    commit = os.environ["RAILWAY_GIT_COMMIT_SHA"]
    _require(re.fullmatch(r"[0-9a-f]{40}", commit) and commit.strip("0")
             and os.getenv("NICO_RELEASE_COMMIT_SHA", commit) == commit)
    client = os.environ["NICO_REQUESTER_GITHUB_CLIENT_ID"]
    _require(re.fullmatch(r"[A-Za-z0-9_]{5,128}", client) and os.getenv("NICO_WEB_WORKERS", "1") == "1")
    return {"provider": "railway", "commit": commit, "github_client_id": client,
            "workers": 1, "replicas": 1, **ids}


def _transport(mode):
    if mode == "direct_authenticated_tls":
        _require(not os.getenv("FORWARDED_ALLOW_IPS"))
        return {"mode": mode, "asgi_scheme": "https", "proxy_headers": False,
                "forwarded_headers": "ignored", "trusted_proxies": []}
    _require(mode == "authenticated_tls_proxy")
    # Uvicorn defaults to 127.0.0.1. Only literal, canonical individual peer
    # addresses are eligible. No hostnames, wildcard, networks or zone IDs.
    peers = os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1").split(",")
    _require(len(set(peers)) == len(peers))
    for value in peers:
        address = ip_address(value)
        _require(str(address) == value and "%" not in value
                 and not address.is_unspecified and not address.is_multicast)
    return {"mode": mode, "asgi_scheme": "https", "proxy_headers": True,
            "forwarded_headers": "strip_then_rebuild", "trusted_proxies": peers,
            "upstream": "authenticated_private_only", "direct_backend_access": "denied"}


def _check_logs():
    # A disabled parent does not disable children. Bounded error and status
    # signals may remain on only under the signed pre-collection exclusions.
    for name in ("uvicorn.access", "uvicorn.asgi"):
        _require(logging.getLogger(name).disabled is True)
    for name in ("uvicorn.error", "httpx", "httpcore"):
        _require(not logging.getLogger(name).isEnabledFor(logging.DEBUG))
    for name, logger in logging.root.manager.loggerDict.copy().items():
        if not isinstance(logger, logging.Logger):
            continue
        if name.startswith(("uvicorn.access.", "uvicorn.asgi.")):
            _require(logger.disabled is True)
        elif name.startswith(("uvicorn.error.", "httpx.", "httpcore.")):
            _require(not logger.isEnabledFor(logging.DEBUG))


def _authenticate(directory, release):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    fd = os.open(_FILE, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _require(_private(info) and 128 < info.st_size <= _MAX_BYTES)
        packed = stream.read(_MAX_BYTES + 1)
    _require(len(packed) == info.st_size)
    body = packed[128:]
    for role, signature in (("owner", packed[:64]), ("reviewer", packed[64:128])):
        verifier = Ed25519PublicKey.from_public_bytes(getattr(release, role).verification_key)
        verifier.verify(signature, _PREFIX + role.encode("ascii") + b"\0" + body)
    return info, body


def _verify_body(body, redirect, deployment, bindings):
    # Construct the complete expected bytes. No extra fields, duplicate JSON
    # keys, free-form evidence, partial hop lists or Boolean/numeric coercion.
    data = json.loads(body)
    transport = _transport(data["transport"]["mode"])
    approved, expires = data["approved_epoch"], data["expires_epoch"]
    _require(type(approved) is type(expires) is int and 0 < approved <= time() < expires)
    rows = []
    for hop, row in zip(_HOPS, data["hops"], strict=True):
        observed, until = row["observed_epoch"], row["valid_until_epoch"]
        _require(type(observed) is type(until) is int and 0 < observed <= approved < expires <= until
                 and until < 253402300800)  # UTC year 10000, reject non-calendar sentinels.
        rows.append({**asdict(hop), "observed_epoch": observed, "valid_until_epoch": until,
                     "controls": _CONTROLS})
    # The approved URL includes the complete DNS name and literal callback
    # path. Both browser legs must traverse the same protected endpoint.
    expected = {"version": "nico.ordinary-review.ingress.v1", "redirect": redirect,
                "deployment": deployment, "bindings": bindings, "hops": rows,
                "transport": transport, "access": "private_participants_only",
                "isolation": "private_authenticated_participant_per_operation",
                "coverage": "all_browser_and_egress_hops_and_drains",
                "browser": {"start": ["GET", redirect], "return": ["GET", redirect],
                            "operations": ["owner", "reviewer", "delivery"]},
                "oauth_egress": [["POST", "https://github.com/login/oauth/access_token"],
                                 ["GET", "https://api.github.com/user"]],
                "approved_epoch": approved, "expires_epoch": expires}
    _require(_encode(expected) == body)
    return expires, transport


def ingress_status(redirect: str) -> str:
    """Private, non-disclosing preflight. Revalidate immediately before use."""
    reason = "private_ingress_release_unverified"
    try:
        from scripts import ordinary_reviewer_sessions_v1 as sessions
        from scripts.ordinary_reviewer_identity_v1 import _REDIRECT

        release = sessions._RELEASE
        _require(type(release) is sessions.Release and type(redirect) is str
                 and _REDIRECT.fullmatch(redirect) and redirect == release.redirect
                 and redirect != os.getenv("NICO_REQUESTER_GITHUB_CALLBACK"))
        members = (release.owner, release.reviewer)
        keys = (release.issuer_key, *(member.verification_key for member in members))
        _require(all(type(member) is sessions.Member and type(member.github_id) is int
                     and member.github_id > 0 and member.principal == f"github:{member.github_id}"
                     for member in members) and release.owner.github_id != release.reviewer.github_id
                 and all(type(key) is bytes and len(key) == 32 and any(key) for key in keys)
                 and len(set(keys)) == 3)
        bindings = {slot: sessions._binding(release, slot) for slot in ("owner", "reviewer")}
        reason = "private_ingress_topology_unverified"
        _topology()
        reason = "private_ingress_deployment_unverified"
        deployment = _deployment()
        reason = "private_ingress_evidence_unauthenticated"
        with _directory() as (directory, _):
            info, body = _authenticate(directory, release)
            reason = "private_ingress_evidence_unverified"
            expires, transport = _verify_body(body, redirect, deployment, bindings)
            reason = "private_ingress_runtime_unverified"
            _check_logs()
            reason = "private_ingress_evidence_changed"
            current = os.stat(_FILE, dir_fd=directory, follow_symlinks=False)
            _require(_private(current) and os.path.samestat(info, current)
                     and info.st_ctime_ns == current.st_ctime_ns and release is sessions._RELEASE
                     and deployment == _deployment() and transport == _transport(transport["mode"])
                     and time() < expires)
        return "verified"
    except Exception:
        return reason


def require_ingress(redirect: str) -> None:
    status = ingress_status(redirect)
    if status != "verified":
        raise PermissionError(status)
