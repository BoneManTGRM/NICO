"""Release-only admission for the Ordinary Railway OAuth round trip.

Before binding, the release owner and privacy reviewer independently verify
the commit/tree pair, GitHub App registration and exhaustive ordered provider
inventory against originals held in provider custody. Include every managed
edge, proxy, protocol server, app, client, drain and exporter, even on failures.
Pin each assurance and effective configuration digest. Both sign the same
canonical controls and deployment with separate release-pinned keys. The
validity window must lie inside every evidence item's effective period.
Withdraw before routing, logging, registration or configuration changes.
Neither requester flags nor local log settings establish provider coverage.
"""
from dataclasses import asdict, dataclass
import json
import os
import re
from time import time
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


@dataclass(frozen=True, slots=True)
class Hop:
    kind: str
    name: str
    assurance_sha256: str
    configuration_sha256: str


@dataclass(frozen=True, slots=True)
class Release:
    tree: str
    registration_sha256: str
    hops: tuple[Hop, ...]
    approved_epoch: int
    expires_epoch: int
    owner_signature: bytes
    reviewer_signature: bytes


# Private release bindings only. No public loader, request or environment override.
_KEYS: tuple[bytes, ...] = ()
_RELEASE: Release | None = None
_KINDS = {"ingress", "proxy", "runtime", "application", "telemetry", "export", "oauth_egress"}
_CONTROLS = {
    "policy": "exclude_before_collection_and_storage",
    "retention_seconds": 0,
    "fields": ["raw_url", "query", "code", "state", "pkce", "launch", "client_secret", "tokens",
               "cookies", "set_cookie", "authorization", "location", "referrer", "request_headers",
               "response_headers", "request_body", "response_body", "exception_details", "locals"],
    "sinks": ["access_log", "protocol_log", "error_log", "audit_log", "metrics", "trace",
              "capture", "error_page", "exception_report", "http_client_instrumentation",
              "log_drain", "export", "retained_evidence"],
    "outcomes": ["success", "redirect", "rejected", "malformed", "tls_error", "parser_error",
                 "invalid_headers", "upgrade", "timeout", "asgi_exception", "provider_error"],
}


def _digest(value, size=64):
    return (type(value) is str and len(value) == size and bool(value.strip("0"))
            and re.fullmatch(r"[a-f0-9]+", value) is not None)


def admitted(front, callback, client_id, terms):
    release = _RELEASE
    keys = _KEYS
    try:
        if (type(release) is not Release or type(keys) is not tuple or len(keys) != 2
                or not all(type(key) is bytes and len(key) == 32 and any(key) for key in keys)
                or keys[0] == keys[1] or not _digest(release.registration_sha256)
                or not _digest(release.tree, 40)
                or type(release.approved_epoch) is not int or type(release.expires_epoch) is not int
                or not 0 < release.approved_epoch <= time() < release.expires_epoch < 253402300800):
            return False
        hops = release.hops
        if (type(hops) is not tuple or not all(type(h) is Hop for h in hops)
                or {h.kind for h in hops} != _KINDS or len({h.name.casefold() for h in hops}) != len(hops)
                or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", h.name)
                           and _digest(h.assurance_sha256) and _digest(h.configuration_sha256)
                           and h.assurance_sha256 != h.configuration_sha256 for h in hops)):
            return False
        deployment = {}
        for name in ("PROJECT", "ENVIRONMENT", "SERVICE", "DEPLOYMENT", "REPLICA"):
            value = os.environ[f"RAILWAY_{name}_ID"]
            uid = UUID(value)
            if not uid.int or str(uid) != value:
                return False
            deployment[name] = value
        commit = os.environ["RAILWAY_GIT_COMMIT_SHA"]
        app_id = os.environ["NICO_REQUESTER_GITHUB_APP_ID"]
        if (not _digest(commit, 40) or os.getenv("NICO_RELEASE_COMMIT_SHA", commit) != commit
                or front != os.environ["NICO_REQUESTER_ORIGIN"]
                or callback != os.environ["NICO_REQUESTER_GITHUB_CALLBACK"]
                or client_id != os.environ["NICO_REQUESTER_GITHUB_CLIENT_ID"]
                or terms != os.environ["NICO_REQUESTER_TERMS_REVISION"]
                or not re.fullmatch(r"[1-9][0-9]{0,18}", app_id)):
            return False
        body = json.dumps({
            "railway": deployment, "commit": commit, "tree": release.tree,
            "origin": front, "terms_revision": terms, "app_id": app_id, "client_id": client_id,
            "registered_callbacks": [callback], "wildcard": False, "pkce": "S256",
            "registration_sha256": release.registration_sha256,
            "approved_epoch": release.approved_epoch, "expires_epoch": release.expires_epoch,
            "hops": [asdict(h) for h in hops], "controls_per_hop": _CONTROLS,
        }, sort_keys=True, separators=(",", ":")).encode("ascii")
        for role, key, signature in zip((b"owner", b"reviewer"), keys,
                                        (release.owner_signature, release.reviewer_signature), strict=True):
            Ed25519PublicKey.from_public_bytes(key).verify(
                signature, b"nico.ordinary-requester.privacy.v1\0" + role + b"\0" + body)
        return release is _RELEASE and keys is _KEYS and time() < release.expires_epoch
    except Exception:
        return False
