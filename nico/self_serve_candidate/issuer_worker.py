"""NICO-owned background issuance using its private, independently commissioned policy."""
from asyncio import wait_for
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
import json
import re

import httpx
from pypdf import PdfReader
from starlette.concurrency import run_in_threadpool

from nico.comprehensive_authorized_report_v1 import AUTOMATED_AUTHORIZER_ROLE, SPANISH_AUTOMATED_AUTHORIZER_ROLE
from nico.comprehensive_authorized_report_v1 import _automated_draft_labels, _has_draft_banner

from .issuer_policy import IssuerPolicy, _NATIVE_ISSUER, current_native_policy
from .pilot_receipt import DISCLOSURES, HEADINGS
from .report_evidence import VERSION as REPORT_EVIDENCE_VERSION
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
        value = json.loads(data)
        if not isinstance(value, dict):
            raise _Ineligible()
        return value


def _expected_cover_facts(assessment, *, locale, repository, commit_sha):
    from nico.v2_dark_branded_cover import _fit_line, _score_pair

    # The bound scoring result stamps both fields. Missing and malformed values
    # cannot stand in for an explicitly retained null or verified numeric zero.
    fields = ("technical_score", "canonical_evidence_adjusted_score")
    if not isinstance(assessment, dict) or locale not in _LOCALES:
        raise _Ineligible()
    for field in fields:
        if field not in assessment:
            raise _Ineligible()
        value = assessment[field]
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100):
            raise _Ineligible()
    spanish = locale == "es-MX"
    technical, adjusted = _score_pair({key: assessment[key] for key in fields}, spanish=spanish)
    return {
        (42, 704): "NICO COMPREHENSIVE",
        (52, 649): "MADUREZ TÉCNICA" if spanish else "TECHNICAL MATURITY",
        (52, 625): technical,
        (186.25, 649): "AJUSTE POR EVIDENCIA" if spanish else "EVIDENCE-ADJUSTED",
        (186.25, 625): adjusted,
        (320.5, 649): "REVISIÓN HUMANA" if spanish else "HUMAN REVIEW",
        (320.5, 625): "No",
        (454.75, 649): "ENTREGA AL CLIENTE" if spanish else "CLIENT DELIVERY",
        (454.75, 625): "Autorizada" if spanish else "Authorized",
        (55, 577): "REPOSITORIO EVALUADO" if spanish else "ASSESSED REPOSITORY",
        (55, 559): _fit_line(repository, "Helvetica-Bold", 11, 502),
        (55, 546): commit_sha,
    }


def _verify_printed_cover(content, expected, *, expected_headline=None):
    if len(content) > _PDF_LIMIT or not content.startswith(b"%PDF-"):
        raise _Ineligible()
    pages = PdfReader(BytesIO(content), strict=True).pages
    if len(pages) < 2:
        raise _Ineligible()
    page = pages[1]
    # The retained authored cover is a portrait US Letter page. Inspect only
    # its named cells, in page space; text elsewhere cannot supply a value.
    if (tuple(page.mediabox) != (0, 0, 612, 792) or tuple(page.cropbox) != (0, 0, 612, 792)
            or page.rotation != 0 or page.user_unit != 1):
        raise _Ineligible()
    found = {}
    # v2_dark_branded_cover._cover uses up to eight single-line drawString
    # calls at these baselines. Read the whole paragraph, including its scope.
    headline_cells = tuple((42, 489 - 13 * i) for i in range(8))

    def text_cell(text, cm, tm, font, size):
        xy = tuple(tm[4:6])
        if not text.strip():
            return
        if expected_headline is not None and 42 <= xy[0] < 570 and 390 <= xy[1] < 500:
            if xy not in headline_cells:
                raise _Ineligible()
        elif xy not in expected:
            return
        if (tuple(cm) != (1, 0, 0, 1, 0, 0) or tuple(tm[:4]) != (1, 0, 0, 1)
                or font is None or size <= 0 or xy in found):
            raise _Ineligible()
        found[xy] = text.strip()

    def check_text_mode(operator, operands, _cm, _tm):
        if operator == b"Tr" and tuple(operands) != (0,):
            raise _Ineligible()

    page.extract_text(visitor_text=text_cell, visitor_operand_before=check_text_mode)
    if expected_headline is not None:
        cells = [xy for xy in headline_cells if xy in found]
        if (not cells or cells != list(headline_cells[:len(cells)])
                or " ".join(found.pop(xy) for xy in cells) != expected_headline):
            raise _Ineligible()
    if found != expected:
        raise _Ineligible()


def _verify_certificate(content, *, locale, run_id, repository, commit_sha, evidence=None, pilot=False):
    if len(content) > _PDF_LIMIT or not content.startswith(b"%PDF-"):
        raise _Ineligible()
    from pypdf.errors import PyPdfError
    try:
        pages = PdfReader(BytesIO(content), strict=True).pages
        if (pilot and len(pages) != 1) or (not pilot and len(pages) < 2):
            raise _Ineligible()
        certificate = pages[0].extract_text()
        lines = [part.strip() for part in certificate.splitlines() if part.strip()]
        if not pilot:
            draft_footers = _automated_draft_labels(run_id)
            if _has_draft_banner(certificate, draft_footers) or any(
                _has_draft_banner(pages[i].extract_text(), draft_footers) for i in range(1, len(pages))
            ):
                raise _Ineligible()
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
        return
    if not isinstance(evidence, dict) or evidence.get("version") != REPORT_EVIDENCE_VERSION:
        raise _Ineligible()
    if locale not in _LOCALES or any(not isinstance(evidence.get(key), str) or not evidence[key]
            for key in ("report_id", "evidence_ledger_id", "original_pdf_sha256", "assessment_evidence_sha256")):
        raise _Ineligible()
    bodies = evidence.get("edition_body_sha256")
    if (not isinstance(bodies, dict) or set(bodies) != set(_LOCALES)
            or not all(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest)
                       for digest in (*bodies.values(), evidence["original_pdf_sha256"], evidence["assessment_evidence_sha256"]))):
        raise _Ineligible()
    # Read the values at their labeled positions. A matching word or hash
    # elsewhere on the page does not establish the certificate field.
    english = locale == "en"
    fields = [
        ("Report status", "Estado del informe", "AUTHORIZED FINAL" if english else "FINAL AUTORIZADO"),
        ("Client delivery", "Entrega al cliente", "AUTHORIZED" if english else "AUTORIZADA"),
        ("Review mode", "Modo de revisión", "AUTOMATED TECHNICAL ASSESSMENT" if english else "EVALUACIÓN TÉCNICA AUTOMATIZADA"),
        ("Human reviewed", "Revisión humana", "NO"),
        ("Authorizer", "Autorizado por", "NICO"),
        ("Authorizer role", "Función de quien autoriza", AUTOMATED_AUTHORIZER_ROLE if english else SPANISH_AUTOMATED_AUTHORIZER_ROLE),
        ("Authorized at", "Fecha de autorización", None),
        ("Run", "Ejecución", run_id),
        ("Repository", "Repositorio", repository),
        ("Commit", "Revisión de código", commit_sha),
        ("Source PDF SHA-256", "SHA-256 del PDF de origen", bodies[locale]),
        ("Report", "Informe", evidence["report_id"]),
        ("Evidence ledger", "Registro de evidencia", evidence["evidence_ledger_id"]),
        ("Original PDF SHA-256", "SHA-256 del PDF original", evidence["original_pdf_sha256"]),
        ("Assessment evidence SHA-256", "SHA-256 de la evidencia evaluada", evidence["assessment_evidence_sha256"]),
    ]
    labels = [field[0 if english else 1] for field in fields]
    if any(lines.count(label) != 1 for label in labels):
        raise _Ineligible()
    positions = [lines.index(label) for label in labels]
    if positions != sorted(positions):
        raise _Ineligible()
    values = {}
    for (key, _, expected), start, end in zip(fields, positions, [*positions[1:], positions[-1] + 2], strict=True):
        value = " ".join(lines[start + 1:end])
        if expected is not None and value != expected:
            raise _Ineligible()
        values[key] = value
    try:
        when = datetime.fromisoformat(values["Authorized at"])
        if when.utcoffset() != UTC.utcoffset(when):
            raise _Ineligible()
    except ValueError as exc:
        raise _Ineligible() from exc
    return values["Assessment evidence SHA-256"]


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
    evidence = None if pilot else {**inspect["report_evidence"], "edition_body_sha256": prepared["edition_body_sha256"]}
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
                                evidence=evidence)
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
