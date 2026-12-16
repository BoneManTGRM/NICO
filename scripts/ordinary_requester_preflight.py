"""Private comparison of authenticated production projections, never an access grant.

Pipe only allowlisted fields to python -m scripts.ordinary_requester_preflight.
No environment dump, network probe, credential, persisted input or public route.
A match describes the frontend contract only. Privacy and release gates are separate.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

from scripts import production_frontend_release_identity as identity

_PROJECT = "prj_aZHoWcMSXHMOTViSGuVjmP6CofZn"
_FRONT = "https://app.nicoaudit.com"
_BACK = "https://nico-production-690a.up.railway.app"
_MAX_BYTES = 16384
_PREFIX = "NICO_REQUESTER_"


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _bounded(record, allowed):
    if type(record) is not dict or record.keys() - set(allowed):
        raise ValueError
    return record


def _compare(record, name, expected):
    if name not in record:
        return "absent"
    if expected is not None and type(record[name]) is str and record[name] == expected:
        return "match"
    if name.endswith("_ENABLED") and record[name] == "0":
        return "disabled"
    return "mismatch"


def compare(record):
    _bounded(record, ("target", "build", "runtime", "serving"))
    patterns = {
        "commit": r"[0-9a-f]{40}", "tree": r"[0-9a-f]{40}",
        "deployment_id": r"dpl_[A-Za-z0-9_-]{1,120}",
        "terms_revision": r"[a-z0-9][a-z0-9._-]{0,63}",
    }
    target = _bounded(record.get("target", {}), patterns)
    pins = {}
    checks = {}
    for name, pattern in patterns.items():
        value = target.get(name)
        pins[name] = value if type(value) is str and re.fullmatch(pattern, value) else None
        checks["target." + name] = _compare(target, name, pins[name])

    common = {key: pins[key] for key in ("commit", "tree", "deployment_id")}
    common.update(project_id=_PROJECT, environment="production")
    controls = {
        "ENTRY_ENABLED": "1", "HANDOFF_ENABLED": "1", "DIRECT_RETURN_ENABLED": "1",
        "TERMS_REVISION": pins["terms_revision"], "ORIGIN": _FRONT, "BACKEND_ORIGIN": _BACK,
    }
    expected = {
        "build": {**common, _PREFIX + "PILOT_BUILD": "0", "assetPrefix": ""},
        "runtime": {**common, **{_PREFIX + k: v for k, v in controls.items()},
                    _PREFIX + "PILOT_ONLY": "0"},
    }
    for scope, fields in expected.items():
        values = _bounded(record.get(scope, {}), fields)
        for key, required in fields.items():
            # A missing projection is unknown. Supply the effective default
            # only after confirming the actual runtime variable is unset.
            checks[f"{scope}.{key}"] = _compare(values, key, required)

    observed = _bounded(record.get("serving", {}), (
        "origin", "http_status", "release_sha", "ui_contract",
        "deployment_environment", "git_ref", "deployment_id_sha256",
    ))
    deployment = pins["deployment_id"]
    fingerprint = hashlib.sha256(deployment.encode("ascii")).hexdigest() if deployment else None
    checks["serving.origin"] = _compare(observed, "origin", _FRONT)
    checks["serving.deployment"] = _compare(observed, "deployment_id_sha256", fingerprint)
    matched = (
        type(observed.get("http_status")) is int
        and observed.get("git_ref") in ("main", "refs/heads/main")
        and identity._release_matches(
            observed, expected_sha=pins["commit"] or "",
            expected_ui_contract=identity.DEFAULT_UI_CONTRACT,
            expected_deployment_environment="production",
        )
    )
    checks["serving.release"] = "match" if matched else "mismatch"
    return checks


def main():
    try:
        data = sys.stdin.buffer.read(_MAX_BYTES + 1)
        if len(sys.argv) != 1 or len(data) > _MAX_BYTES:
            raise ValueError
        checks = compare(json.loads(data.decode("utf-8"), object_pairs_hook=_unique))
    except (ValueError, OSError, RecursionError, TypeError):
        checks = {"projection": "invalid"}
    matched = all(status == "match" for status in checks.values())
    print(json.dumps({"frontend_match": matched, "authorization": "none", "checks": checks}))
    return 0 if matched else 1


if __name__ == "__main__":
    raise SystemExit(main())
