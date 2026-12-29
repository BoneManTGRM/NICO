"""Trust boundary for the dedicated requester listener. No network or issuer."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

MODE = "NICO_REQUESTER_SAME_ORIGIN"
CALLBACK_PATH = "/requester/self-serve/railway-callback"
# No signer is enrolled. Only a separately reviewed source change may add
# an independent verifier's public key. Never load a trust root from the app.
_VERIFIER_KEY: bytes | None = None
_DIRECTORY = Path("/run/nico/requester")
_PROOFS = frozenset({
    "tcp_tls_passthrough", "certificate_custody", "provider_pre_storage_privacy",
    "dns_only", "dedicated_host_all_ports", "github_exact_callback",
    "closed_legacy_ingress", "approved_release",
})


def requested():
    return os.getenv(MODE, "0") != "0"


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


@dataclass(frozen=True)
class Admission:
    origin: str
    terms: str
    script_hash: str
    receipt_hash: str
    listener_port: int
    expires: int

    @property
    def callback(self):
        return self.origin + CALLBACK_PATH

    def current(self):
        return authorized() == self


def _pin(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) and value != "0"*64


def authorized():
    """Revalidate original signed bytes on every request. Environment only narrows."""
    if (_VERIFIER_KEY is None or os.getenv(MODE) != "1" or "VERCEL" in os.environ
            or os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") != "0"
            or any(os.getenv("NICO_REQUESTER_" + flag) != "1" for flag in (
                "ENTRY_ENABLED", "PREFILL_ENABLED", "PREFILL_RETENTION_VERIFIED",
                "DIRECT_RETURN_ENABLED", "HANDOFF_ENABLED"))):
        return None
    try:
        raw = (_DIRECTORY / "admission.json").read_bytes()
        signature = (_DIRECTORY / "admission.sig").read_bytes()
        if not 0 < len(raw) <= 8192 or len(signature) != 64:
            return None
        Ed25519PublicKey.from_public_bytes(_VERIFIER_KEY).verify(
            signature, b"nico-requester-origin-v1\x00" + raw)
        doc = json.loads(raw, object_pairs_hook=_unique)
        if set(doc) != {"origin", "callback", "client", "app", "terms", "script_sha256",
                        "issued", "expires", "proofs", "revision", "deployment", "service",
                        "environment", "project", "listener_port", "chain_sha256"}:
            return None
        origin = doc["origin"]
        # One reserved hostname. No wildcard, alternate spelling, implicit/default
        # port, path, userinfo, IP, query, fragment, or production frontend alias.
        match = re.fullmatch(r"https://requester\.nicoaudit\.com:([1-9][0-9]{3,4})", origin)
        if not match or not 1024 <= int(match[1]) <= 65535:
            return None
        port = doc["listener_port"]
        if type(port) is not int or not 1024 <= port <= 65535:
            return None
        if doc["callback"] != origin + CALLBACK_PATH or not _pin(doc["script_sha256"]):
            return None
        if (doc["project"] != "4b5ff41e-ec40-486c-8461-83475ffa90a9"
                or doc["environment"] != "760805be-2eb2-4ef4-a476-5e10def95786"
                or not re.fullmatch("[0-9a-f]{40}", doc["revision"]) or doc["revision"] == "0"*40
                or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,63}", doc["terms"])):
            return None
        for field in ("service", "deployment"):
            if not re.fullmatch("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", doc[field]):
                return None
        if (not _pin(doc["chain_sha256"])
                or sha256((_DIRECTORY / "fullchain.pem").read_bytes()).hexdigest() != doc["chain_sha256"]
                or os.getenv("NICO_RELEASE_COMMIT_SHA", doc["revision"]) != doc["revision"]
                or "SSLKEYLOGFILE" in os.environ):
            return None
        bindings = {
            "NICO_REQUESTER_ORIGIN": origin, "NICO_REQUESTER_BACKEND_ORIGIN": origin,
            "NICO_REQUESTER_GITHUB_CALLBACK": doc["callback"],
            "NICO_REQUESTER_GITHUB_CLIENT_ID": doc["client"],
            "NICO_REQUESTER_GITHUB_APP_ID": doc["app"],
            "NICO_REQUESTER_TERMS_REVISION": doc["terms"],
            "RAILWAY_GIT_COMMIT_SHA": doc["revision"],
            **{"RAILWAY_"+k.upper()+"_ID": doc[k] for k in
               ("project", "environment", "service", "deployment")},
        }
        if any(type(v) is not str or not v or os.getenv(k) != v for k, v in bindings.items()):
            return None
        issued, expires = doc["issued"], doc["expires"]
        if (type(issued) is not int or type(expires) is not int
                or not issued <= time.time() < expires <= issued + 3600):
            return None
        proofs = doc["proofs"]
        if (type(proofs) is not dict or set(proofs) != _PROOFS
                or not all(_pin(v) for v in proofs.values())):
            return None
        return Admission(origin, doc["terms"], doc["script_sha256"], sha256(raw).hexdigest(), port, expires)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, InvalidSignature):
        return None


def checked_script(admission):
    data = (_DIRECTORY / "requester.js").read_bytes()
    if not data or sha256(data).hexdigest() != admission.script_hash:
        raise ValueError("unverified requester client")
    return data


def listener_options(argv):
    """Admit only the stock single-worker launch shape on the attested port."""
    admission = authorized()
    if (not admission or any(k.startswith("UVICORN_") for k in os.environ)
            or argv != ["uvicorn", "nico.api.specialist_ship_ready_bootstrap:app",
                        "--host", "0.0.0.0", "--port", str(admission.listener_port),
                        "--workers", "1"]):
        raise SystemExit("dedicated requester unavailable")
    key = _DIRECTORY / "privkey.pem"
    chain = _DIRECTORY / "fullchain.pem"
    try:
        info = key.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o400 or info.st_nlink != 1
                or key.resolve(strict=True) != key or chain.resolve(strict=True) != chain
                or not chain.is_file() or os.access(_DIRECTORY, os.W_OK)):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise SystemExit("dedicated requester unavailable") from None
    options = ["--no-proxy-headers", "--no-server-header", "--ws", "none",
               "--ssl-keyfile", str(key), "--ssl-certfile", str(chain)]
    return options, admission.receipt_hash
