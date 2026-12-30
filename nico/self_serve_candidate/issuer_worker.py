"""NICO-owned background issuance using its private, independently commissioned policy."""
from asyncio import wait_for
from hashlib import sha256
from io import BytesIO
import json
import re

import httpx
from pypdf import PdfReader
from starlette.concurrency import run_in_threadpool

from .issuer_policy import IssuerPolicy, _NATIVE_ISSUER, current_native_policy
from .pilot_receipt import DISCLOSURES, HEADINGS
from .run_identity import is_requester_run_id

_PREFIX = "/internal/requester-reports"
_LOCALES = ("en", "es-MX")
_PDF_LIMIT = 16 * 1024 * 1024
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class _Ineligible(ValueError):
    """A candidate could not satisfy the delegation or the exact artifact checks."""


async def _read(client, method, path, *, payload=None, language=None, limit=32_768):
    # Only fixed relative paths made from verified run IDs/locale are used. Never
    # follow redirects. Native maintenance uses only an in-process transport.
    async with client.stream(method, _PREFIX + path, json=payload, follow_redirects=False) as response:
        if response.status_code in (404, 409) and path != "/candidates":
            raise _Ineligible()
        if response.status_code != 200:
            raise RuntimeError("issuer_backend_unavailable")
        mime = "application/pdf" if language else "application/json"
        if (response.headers.get("Content-Type") != mime
                or (language and response.headers.get("Content-Language") != language)):
            raise _Ineligible()
        data = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=16_384):
            if len(chunk) > limit - len(data):
                raise _Ineligible()
            data.extend(chunk)
        if language:
            return bytes(data)
        try:
            value = json.loads(data)
        except (ValueError, RecursionError) as exc:
            # A malformed receipt leaves this run unconfirmed. Keep processing
            # the other candidates and allow the next sweep to retry it.
            raise RuntimeError("issuer_receipt_unavailable") from exc
        if not isinstance(value, dict):
            raise RuntimeError("issuer_receipt_unavailable")
        return value


def _verify_certificate(content, *, locale, run_id, repository, commit_sha, pilot=False, require_disclosure=False):
    if not content.startswith(b"%PDF-"):
        raise _Ineligible()
    from pypdf.errors import PyPdfError
    try:
        pages = PdfReader(BytesIO(content), strict=True).pages
        if pilot and len(pages) != 1:
            raise _Ineligible()
        first_page = pages[0]
        # ReportLab draws each table cell separately. pypdf may join adjacent
        # columns in plain text, so retain cell boundaries for exact checks.
        lines = []

        def collect(text, *_):
            lines.extend(part.strip() for part in text.splitlines() if part.strip())

        first_page.extract_text(visitor_text=collect)
    except (PyPdfError, IndexError, KeyError, ValueError) as exc:
        raise _Ineligible() from exc
    if pilot:
        labels = (("Human reviewed", "Issuer", "Run", "Repository", "Commit", "Fixture PDF SHA-256")
                  if locale == "en" else
                  ("Revisión humana", "Emisor", "Ejecución", "Repositorio", "Revisión de código",
                   "SHA-256 del PDF de prueba"))
        prefix = [HEADINGS[locale], DISCLOSURES[locale]]
        for label, value in zip(labels[:-1], ("NO", "NICO", run_id, repository, commit_sha), strict=True):
            prefix.extend((label, value))
        if (lines[:-1] != prefix + [labels[-1]] or not re.fullmatch("[0-9a-f]{64}", lines[-1])):
            raise _Ineligible()
        return lines[-1]
    if require_disclosure:
        disclosure = ("Automated evidence-based assessment by NICO. No independent certification."
                      if locale == "en" else "Evaluación automatizada de NICO basada en evidencia. Sin certificación independiente.")
        if " ".join(" ".join(lines).split()).count(disclosure) != 1:
            raise _Ineligible()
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
    for index, expected in ((0, mode), (1, "NO"), (2, "NICO"), (4, run_id), (5, repository), (6, commit_sha)):
        value = " ".join(lines[positions[index] + 1:positions[index + 1]])
        if value != expected:
            raise _Ineligible()
    reason = "Authorization reason" if locale == "en" else "Motivo de la autorización"
    if lines.count(reason) != 1:
        raise _Ineligible()
    digest = " ".join(lines[positions[-1] + 1:lines.index(reason)])
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise _Ineligible()
    return digest


async def _process(client, policy, candidate, *, pilot=False):
    run_id = candidate["run_id"]
    revision = candidate["revision"]
    repository = candidate["repository"]
    commit = candidate["commit_sha"]
    if (not is_requester_run_id(run_id) or type(revision) is not int or revision <= 0
            or not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository) or not policy.allows_commit(commit)):
        raise _Ineligible()
    path = "/" + run_id + "/"
    inspect = await _read(client, "GET", path + "inspect")
    identity = inspect["expected_artifact_identity"]
    if (type(inspect["recipient_actor_id"]) is not int or inspect["recipient_actor_id"] != policy.recipient_actor_id
            or identity["run_id"] != run_id or type(identity["revision"]) is not int
            or identity["revision"] != revision or inspect["repository"] != repository or inspect["commit_sha"] != commit):
        raise _Ineligible()
    # This is an issuer-owned delegation for this exact actor, installation,
    # repository and commit. NICO independently enforces the review gate and
    # matches it to the accepted reservation in the grant transaction.
    intent = {"recipient_actor_id": policy.recipient_actor_id, "expected_artifact_identity": identity,
              "policy_scope": policy.model_dump(), "automated_authorization_confirmed": True,
              "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
    prepared = await _read(client, "POST", path + "prepare", payload=intent)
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
        content = await _read(client, "POST", path + "read-" + lang, payload=intent,
                        language=lang, limit=expected["size"])
        verified[lang] = {"size": len(content), "sha256": sha256(content).hexdigest()}
        if verified[lang] != expected:
            raise _Ineligible()
        await run_in_threadpool(_verify_certificate, content, locale=lang, run_id=run_id,
                                repository=repository, commit_sha=commit, pilot=pilot,
                                require_disclosure=not pilot)
    if verified["en"]["sha256"] == verified["es-MX"]["sha256"]:
        raise _Ineligible()
    result = await _read(client, "POST", path + "activate", payload={**intent, "editions": verified})
    if result != {"state": "active", "human_reviewed": False}:
        raise RuntimeError("issuer_receipt_unavailable")


async def reconcile_requester_reports(client, *, policy, after=None, pilot=False):
    """One bounded page for NICO's private issuer. Pass next_after to continue."""
    policy = IssuerPolicy.model_validate(policy)
    if after is not None and not is_requester_run_id(after):
        raise ValueError("invalid_issuer_cursor")
    data = await _read(client, "POST", "/candidates",
                 payload={"policy_scope": policy.model_dump(), "after": after})
    runs, cursor = data["runs"], data["next_after"]
    if (not isinstance(runs, list) or len(runs) > 16
            or cursor is not None and (not is_requester_run_id(cursor) or cursor <= (after or ""))):
        raise ValueError("invalid_issuer_page")
    activated = blocked = unconfirmed = 0
    for candidate in runs:
        try:
            await _process(client, policy, candidate, pilot=pilot)
        except (_Ineligible, KeyError, TypeError):
            blocked += 1
        except (httpx.HTTPError, RuntimeError):
            # This run may already be active if a commit acknowledgment was lost.
            # Revisit it next sweep without starving other candidates on this page.
            unconfirmed += 1
        else:
            activated += 1
    result = {"activated": activated, "blocked": blocked, "next_after": cursor}
    if unconfirmed:
        result["unconfirmed"] = unconfirmed
    return result


def native_issuer_client(app, *, halt=None):
    async def trusted(scope, receive, send):
        # The dedicated listener requires its exact in-process capability.
        # Never propagate it to an arbitrary ASGI target or a network request.
        bound = getattr(app.state, "requester_tls_admission", None)
        if bound is not None:
            if (scope.get("type") != "http" or not scope.get("path", "").startswith(_PREFIX + "/")
                    or not bound.current()):
                raise RuntimeError("issuer_origin_unavailable")
            epoch = getattr(app.state, "requester_ipc_epoch", None)
            if epoch is not None:
                # Keep issue authority private. No TLS opcode maps to this entry.
                from .requester_wire import CORE
                epoch.current(CORE)
            scope = {**scope, "nico.requester": bound}
        await app({**scope, "nico.requester_issuer": _NATIVE_ISSUER, "nico.requester_issuer_halt": halt}, receive, send)

    # ASGI dispatch to this application only. It opens no socket and cannot
    # reach the production or preview host of another environment.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=trusted), base_url="https://nico-issuer.invalid",
                             trust_env=False, follow_redirects=False)


async def maintain_requester_issuance(app, halt, *, interval, pilot=False):
    cursor = None
    async with native_issuer_client(app, halt=halt) as client:
        while not halt.is_set():
            try:
                policy = await run_in_threadpool(current_native_policy)
                if policy is not None:
                    from contextlib import nullcontext
                    from nico.requester_activity import activity

                    async with (nullcontext() if pilot else activity(app)):
                        result = await reconcile_requester_reports(client, policy=policy, after=cursor, pilot=pilot)
                    cursor = result["next_after"]
                    app.state.requester_issuer_status = "unconfirmed" if result.get("unconfirmed") else "ready"
                else:
                    app.state.requester_issuer_status = "awaiting_configuration"
                    cursor = None
            except Exception:
                # A malformed candidate, storage outage or bad issuer configuration
                # must not interrupt requester admission or enable publication.
                app.state.requester_issuer_status = "unavailable"
                cursor = None
            try:
                await wait_for(halt.wait(), timeout=interval)
            except TimeoutError:
                pass
