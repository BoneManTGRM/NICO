"""Process eligible requests from the independently commissioned SARA service."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import time

import httpx
from pypdf import PdfReader

from .issuer_policy import IssuerPolicy
from .run_identity import is_requester_run_id

_BACKEND = "https://nico-production-690a.up.railway.app"
_PREFIX = "/internal/requester-reports"
_LOCALES = ("en", "es-MX")
_PDF_LIMIT = 16 * 1024 * 1024
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class _Ineligible(ValueError):
    """A candidate could not satisfy the delegation or the exact artifact checks."""


def _read(client, method, path, credential, *, payload=None, language=None, limit=32_768):
    # Only fixed relative paths made from verified run IDs/locale are used. Never
    # follow a redirect carrying the scoped service credential.
    with client.stream(method, _PREFIX + path, headers={"x-nico-admin-token": credential},
                       json=payload, follow_redirects=False) as response:
        if response.status_code in (404, 409) and path != "/candidates":
            raise _Ineligible()
        if response.status_code != 200:
            raise RuntimeError("issuer_backend_unavailable")
        mime = "application/pdf" if language else "application/json"
        if (response.headers.get("Content-Type") != mime
                or (language and response.headers.get("Content-Language") != language)):
            raise _Ineligible()
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=16_384):
            if len(chunk) > limit - len(data):
                raise _Ineligible()
            data.extend(chunk)
        if language:
            return bytes(data)
        value = json.loads(data)
        if not isinstance(value, dict):
            raise _Ineligible()
        return value


def _verify_certificate(content, *, locale, run_id, repository, commit_sha):
    if not content.startswith(b"%PDF-"):
        raise _Ineligible()
    from pypdf.errors import PyPdfError
    try:
        first_page = PdfReader(BytesIO(content), strict=True).pages[0]
        lines = [part.strip() for part in first_page.extract_text().splitlines() if part.strip()]
    except (PyPdfError, IndexError, KeyError, ValueError) as exc:
        raise _Ineligible() from exc
    if locale == "en":
        labels = ("Review mode", "Human reviewed", "Authorizer", "Authorizer role",
                  "Run", "Repository", "Commit", "Approved source PDF SHA-256")
        mode = "AUTOMATED TECHNICAL ASSESSMENT"
    else:
        labels = ("Modo de revisión", "Revisión humana", "Autorizado por", "Función de quien autoriza",
                  "Ejecución", "Repositorio", "Revisión de código", "SHA-256 del PDF de origen")
        mode = "EVALUACIÓN TÉCNICA AUTOMATIZADA"
    if any(lines.count(label) != 1 for label in labels):
        raise _Ineligible()
    positions = [lines.index(label) for label in labels]
    if positions != sorted(positions):
        raise _Ineligible()
    for index, expected in ((0, mode), (1, "NO"), (2, "SARA"), (4, run_id), (5, repository), (6, commit_sha)):
        value = " ".join(lines[positions[index] + 1:positions[index + 1]])
        if value != expected:
            raise _Ineligible()


def _process(client, credential, policy, candidate):
    run_id = candidate["run_id"]
    revision = candidate["revision"]
    repository = candidate["repository"]
    if (not is_requester_run_id(run_id) or type(revision) is not int or revision <= 0
            or not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)):
        raise _Ineligible()
    path = "/" + run_id + "/"
    inspect = _read(client, "GET", path + "inspect", credential)
    identity = inspect["expected_artifact_identity"]
    if (type(inspect["recipient_actor_id"]) is not int or inspect["recipient_actor_id"] != policy.recipient_actor_id
            or identity["run_id"] != run_id or type(identity["revision"]) is not int
            or identity["revision"] != revision):
        raise _Ineligible()
    # This is an issuer-owned delegation for this exact actor, installation,
    # repository and commit. NICO independently enforces the review gate and
    # matches it to the accepted reservation in the grant transaction.
    intent = {"recipient_actor_id": policy.recipient_actor_id, "expected_artifact_identity": identity,
              "policy_scope": policy.model_dump(), "automated_authorization_confirmed": True,
              "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
    prepared = _read(client, "POST", path + "prepare", credential, payload=intent)
    seals = prepared["editions"]
    if prepared.get("human_reviewed") is not False or not isinstance(seals, dict) or set(seals) != set(_LOCALES):
        raise _Ineligible()
    verified = {}
    for lang in _LOCALES:
        expected = seals[lang]
        if (not isinstance(expected, dict) or type(expected.get("size")) is not int
                or not 4 < expected["size"] <= _PDF_LIMIT or not isinstance(expected.get("sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", expected["sha256"])):
            raise _Ineligible()
        content = _read(client, "POST", path + "read-" + lang, credential, payload=intent,
                        language=lang, limit=expected["size"])
        verified[lang] = {"size": len(content), "sha256": sha256(content).hexdigest()}
        if verified[lang] != expected:
            raise _Ineligible()
        _verify_certificate(content, locale=lang, run_id=run_id, repository=repository, commit_sha=policy.commit_sha)
    if verified["en"]["sha256"] == verified["es-MX"]["sha256"]:
        raise _Ineligible()
    result = _read(client, "POST", path + "activate", credential, payload={**intent, "editions": verified})
    if result != {"state": "active", "human_reviewed": False}:
        raise RuntimeError("issuer_receipt_unavailable")


def reconcile_requester_reports(client, *, credential, policy, after=None):
    """One bounded page for the trusted SARA caller; pass next_after to continue."""
    policy = IssuerPolicy.model_validate(policy)
    if not credential or not isinstance(credential, str) or not credential.isascii():
        raise ValueError("issuer_credential_required")
    if after is not None and not is_requester_run_id(after):
        raise ValueError("invalid_issuer_cursor")
    data = _read(client, "POST", "/candidates", credential,
                 payload={"policy_scope": policy.model_dump(), "after": after})
    runs, cursor = data["runs"], data["next_after"]
    if (not isinstance(runs, list) or len(runs) > 16
            or cursor is not None and (not is_requester_run_id(cursor) or cursor <= (after or ""))):
        raise ValueError("invalid_issuer_page")
    activated = blocked = 0
    for candidate in runs:
        try:
            _process(client, credential, policy, candidate)
        except (_Ineligible, KeyError, TypeError):
            blocked += 1
        else:
            activated += 1
    return {"activated": activated, "blocked": blocked, "next_after": cursor}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-file", required=True, type=Path, help="Issuer-owned exact delegation JSON")
    parser.add_argument("--after", help="Resume after this run selector")
    parser.add_argument("--watch", action="store_true", help="Scan successive pages and repeat every 60 seconds")
    args = parser.parse_args()
    if os.getenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED") != "1":
        parser.exit(2, "Requester automatic issuance is disabled.\n")
    cursor = args.after
    with httpx.Client(base_url=_BACKEND, trust_env=False, follow_redirects=False,
                      timeout=httpx.Timeout(90, connect=5)) as client:
        while True:
            try:
                # Read delegation for each page so a restart or config rotation does
                # not retain a removed policy. No credential goes into output.
                policy = IssuerPolicy.model_validate_json(args.policy_file.read_bytes())
                outcome = reconcile_requester_reports(
                    client, credential=os.environ["NICO_SARA_OPERATOR_PASSWORD"], policy=policy, after=cursor)
            except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError):
                if not args.watch:
                    parser.exit(1, "Issuer reconciliation unavailable.\n")
                print("Issuer reconciliation unavailable.", flush=True)
                time.sleep(60)
                continue
            print(json.dumps(outcome), flush=True)
            if not args.watch:
                return
            cursor = outcome["next_after"]
            if cursor is None:
                time.sleep(60)


if __name__ == "__main__":
    main()
