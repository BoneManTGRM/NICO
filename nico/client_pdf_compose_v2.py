from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pypdf import PdfReader, PdfWriter

from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

if TYPE_CHECKING:
    from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRange, CoveragePageRequest

VERSION = "nico.client-pdf-compose.v3.11"
CORE_REVIEW_COMPANION_PAGES = 8

_REVIEW_SECTION_HEADINGS = (
    "functional qa",
    "qa funcional",
    "platform parity",
    "paridad de plataformas",
    "historical trends and change failure",
    "tendencias historicas y fallos de cambio",
    "requirements traceability",
    "trazabilidad de requisitos",
    "stakeholder and business alignment",
    "alineacion comercial y de partes interesadas",
    "risk reduction and executive briefing",
    "reduccion de riesgo y resumen ejecutivo",
    "six-month roadmap",
    "hoja de ruta de seis meses",
    "staffing, sequencing, and cost",
    "personal, secuencia y costo",
)

_CI_BOUNDARY_HEADINGS = (
    "ci/cd operational readiness and historical health",
    "preparacion operativa y salud historica de ci/cd",
)

_LEGACY_REGISTER_SECTION_HEADINGS = (
    "detailed findings register",
    "registro detallado de hallazgos",
    "finding and remediation register",
    "registro de hallazgos y remediacion",
)

_REGISTER_SECTION_RESUME_HEADINGS = (
    "six-month execution roadmap",
    "hoja de ruta de ejecucion de seis meses",
    "staffing and sequencing",
    "personal y secuenciacion",
    "how to use this report",
    "como usar este informe",
    "scope boundary and unassessed risk",
    "limite de alcance y riesgo no evaluado",
    *_REVIEW_SECTION_HEADINGS,
    *_CI_BOUNDARY_HEADINGS,
    "evidence appendix",
    "apendice de evidencia",
)


def _normalized(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(value or ""))
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.casefold().split())


_APPROVAL_BOUNDARY_LINES = frozenset(_normalized(value) for value in (EN_BOUNDARY, ES_BOUNDARY))


def _meaningful_lines(value: str) -> list[str]:
    output: list[str] = []
    lines = [_normalized(raw) for raw in str(value or "").splitlines() if _normalized(raw)]
    index = 0
    while index < len(lines):
        line = lines[index]
        # Treat only consecutive lines that reconstruct the entire known footer
        # as approval chrome. Partial or interleaved text remains evidence.
        for boundary in _APPROVAL_BOUNDARY_LINES:
            joined = line
            end = index + 1
            while boundary.startswith(joined + " ") and end < len(lines):
                joined += " " + lines[end]
                end += 1
            if joined == boundary:
                index = end
                break
        else:
            if not line.startswith("nico comprehensive ·") and not re.fullmatch(
                r"(?:page|pagina) \d+", line
            ):
                output.append(line)
            index += 1
    return output


def _page_heading(value: str, headings: tuple[str, ...]) -> bool:
    lines = _meaningful_lines(value)
    if not lines:
        return False
    first = lines[0]
    return any(first == heading or first.startswith(f"{heading} ") for heading in headings)



def _wrapped_ci_boundary_body(text: str) -> tuple[str, ...] | None:
    """Recognize only a standalone two-line CI/CD boundary title."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 3:
        return None
    first = _normalized(lines[0])
    if not any(heading.startswith(first + " ") and
               _normalized(lines[0] + " " + lines[1]) == heading
               for heading in _CI_BOUNDARY_HEADINGS):
        return None
    # Remove only our final document-number footer. Preserve every other
    # character (including accents, punctuation, order and all evidence).
    if re.fullmatch(r"(?:document page|pagina del documento) \d+ (?:of|de) \d+",
                    _normalized(lines[-1])):
        lines.pop()
    return tuple(lines)


_LEGACY_COVER_TITLES = frozenset((
    "comprehensive technical assessment",
    "evaluacion tecnica integral",
))


def _secondary_legacy_cover(value: str) -> bool:
    """Recognize title/identity-only covers without discarding mixed evidence."""
    lines = _meaningful_lines(value)
    if lines and lines[0] == "nico":
        lines = lines[1:]
    if not lines:
        return False
    title = lines[0]
    end = 1
    while any(known.startswith(title + " ") for known in _LEGACY_COVER_TITLES) and end < len(lines):
        title += " " + lines[end]
        end += 1
    if title not in _LEGACY_COVER_TITLES:
        return False
    lines = [title, *lines[end:]]
    if len(lines) == 1:
        return True

    fields: set[str] = set()
    for line in lines[1:]:
        if re.fullmatch(r"(?:document page|pagina del documento) \d+ (?:of|de) \d+", line):
            continue
        if re.fullmatch(r"(?:(?:https?://[^/\s]+/)|(?:[\w-]+\.)+[\w-]+/)?[\w.-]+/[\w.-]+/?", line):
            continue
        for field, pattern in (
            ("commit", r"(?:immutable commit|commit inmutable): [0-9a-f]{40}"),
            ("run", r"(?:run id|id de ejecucion): [a-z0-9][a-z0-9_.:-]{0,127}"),
            ("generated", r"(?:generated|generado): (\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)"),
        ):
            match = re.fullmatch(pattern, line)
            if match:
                if field in fields:
                    return False
                if field == "generated":
                    try:
                        datetime.fromisoformat(match[1].replace("z", "+00:00"))
                    except ValueError:
                        return False
                fields.add(field)
                break
        else:
            # Empty/malformed metadata or substantive tails are not cover proof.
            return False
    return fields == {"commit", "run", "generated"}


def _finding_detail(value: str) -> bool:
    text = _normalized(value)
    if "nico-finding-" in text and "exact source" in text and (
        "implementation sequence" in text or "disposition" in text
    ):
        return True
    return "nico-code-" in text and "action:" in text and "cyclomatic_complexity" in text


_LEGACY_REGISTER_FIELD_LABELS = frozenset((
    "category / status", "location", "layer 1 — evidence / fact",
    "layer 2 — interpretation", "layer 3 — business inference",
    "layer 4 — recommendation", "owner / effort", "cost of inaction",
    "residual risk", "acceptance criteria", "roadmap / backlog",
    "campo", "categoria / estado", "ubicacion", "hecho observado",
    "interpretacion", "impacto empresarial", "recomendacion",
    "responsable / esfuerzo", "costo de no actuar", "riesgo residual",
))


def _legacy_register_continuation(lines: list[str]) -> bool:
    """Recognize legacy finding/field starts, never arbitrary following pages."""
    if not lines:
        return False
    return bool(re.match(r"^p[0-4]\s*[·•]\s+", lines[0])) or (
        lines[0] in _LEGACY_REGISTER_FIELD_LABELS
    )


def _optional_pdf_reader(pdf: bytes | None, *, label: str) -> PdfReader | None:
    if pdf is None:
        return None
    if not pdf.startswith(b"%PDF"):
        raise ValueError(f"compact client composition requires a valid {label} PDF")
    return PdfReader(io.BytesIO(pdf))


def _retained_primary_pages(base: PdfReader, ci_boundary: PdfReader | None) -> list[Any]:
    retained: list[Any] = []
    replacing_legacy_register = False
    preserving_primary_tail = False
    replacement_ci_body = (
        _wrapped_ci_boundary_body(ci_boundary.pages[0].extract_text() or "")
        if ci_boundary is not None and len(ci_boundary.pages) == 1 else None
    )
    from nico.comprehensive_pdf_reflow_v1 import _content_lines, _has_standard_header
    for page_index, page in enumerate(base.pages):
        extracted = page.extract_text() or ""

        lines = _meaningful_lines(extracted)
        register_starts = [index for index, line in enumerate(lines)
                           if line in _LEGACY_REGISTER_SECTION_HEADINGS]
        primary_starts = [index for index, line in enumerate(lines)
                          if line in _REGISTER_SECTION_RESUME_HEADINGS]
        preserve_primary_content = bool(primary_starts)
        if register_starts:
            start = register_starts[0]
            following_primary = any(index > start for index in primary_starts)
            replacing_legacy_register = not following_primary
            preserving_primary_tail = following_primary
            if start > 0 or following_primary:
                # Mixed pages contain primary content: retain their actual bytes,
                # even when this leaves a small superseded register fragment.
                retained.append(page)
            continue
        if replacing_legacy_register:
            if primary_starts:
                replacing_legacy_register = False
                preserving_primary_tail = True
                if primary_starts[0] > 0:
                    # A new section can start below a continued finding table.
                    retained.append(page)
                    continue
            elif _legacy_register_continuation(lines):
                continue
            else:
                # Unknown content is not proof of another finding page. End the
                # discard state and let the unchanged page budget fail closed
                # rather than silently consuming the rest of the report.
                replacing_legacy_register = False
                preserve_primary_content = True
                preserving_primary_tail = True
        # Apply the existing final-reflow empty-page rule before the intermediate
        # budget. A footer-only overflow must not displace required report content.
        if _has_standard_header(extracted) and not _content_lines(extracted):
            continue
        lines = _meaningful_lines(extracted)
        # The companion replaces generic section summaries, not detailed stage
        # evidence. Its bounded planning summary cannot substitute for retained
        # work packages and dependencies. Repeated source-renderer evidence
        # headings identify continuation pages as well as the initial stage page.
        detailed_review_evidence = bool(lines and _page_heading(extracted, _REVIEW_SECTION_HEADINGS) and (
            any(line.startswith(("stage id:", "id de etapa:")) for line in lines)
            or any(label in lines[0] for label in ("retained evidence", "evidencia conservada"))
        ))
        if ci_boundary is not None and _page_heading(
            extracted,
            _CI_BOUNDARY_HEADINGS,
        ):
            # The separately rendered boundary is the authoritative physical
            # edition. Retaining the base copy as well creates two body pages
            # for one semantic section and shifts every later TOC target.
            continue
        if (replacement_ci_body is not None and page_index > 0 and not page.get("/Annots")
                and _wrapped_ci_boundary_body(extracted) == replacement_ci_body):
            # Wrapped appendix title defeated the first-line rule above. Drop
            # the retained copy only when the replacement preserves its body.
            continue
        if _page_heading(
            extracted,
            (
                "evidence appendix",
                "apendice de evidencia",
            ),
        ):
            break
        if not detailed_review_evidence and _page_heading(
            extracted,
            (
                "analyzer applicability and provenance",
                "procedencia y aplicabilidad de analizadores",
                "human review and acceptance gate",
                "puerta de revision humana y aceptacion",
                "puerta de revision y aceptacion humana",
                *_REVIEW_SECTION_HEADINGS,
            ),
        ):
            continue
        if page_index > 0 and _secondary_legacy_cover(extracted):
            # The branded cover is retained as page zero. A second legacy title
            # page has no independent evidence and would create duplicate title,
            # pagination, and generated-at facts.
            continue
        # A finding reference cannot override a primary-section decision, even
        # on a continuation page without a repeated heading. Only a new explicit
        # legacy register boundary resets preservation of the primary tail.
        if not (preserve_primary_content or preserving_primary_tail) and _finding_detail(extracted):
            continue
        retained.append(page)

    if not retained:
        raise ValueError("client-ready PDF composition removed every primary report page")

    return retained


def compose_compact_client_pdf(
    base_pdf: bytes,
    register_pdf: bytes,
    gate_pdf: bytes,
    *,
    review_pdf: bytes | None = None,
    ci_boundary_pdf: bytes | None = None,
    human_evidence_pdf: bytes | None = None,
    page_limit: int | None = None,
    coverage_page: CoveragePageRequest | None = None,
    coverage_receipt: list[CoveragePageRange] | None = None,
) -> bytes:
    """Retain one cover, the decision body, and every required client page.

    The legacy premium body can contain its own title page after the branded cover
    is applied. That second cover is not evidence and can introduce a second
    generated timestamp, so it is removed here. Review and CI/CD boundary pages
    are included in full before any explicit caller budget is checked. They are
    never silently truncated. Ordinary reports grow with retained evidence. ``page_limit`` is
    an explicit legacy caller constraint, not a publication default.
    """

    if page_limit is not None and (type(page_limit) is not int or page_limit < 1):
        raise ValueError("explicit PDF page limit must be a positive integer or None")
    if not base_pdf.startswith(b"%PDF"):
        raise ValueError("compact client composition requires a valid base PDF")
    if not register_pdf.startswith(b"%PDF"):
        raise ValueError("compact client composition requires a valid register PDF")
    if not gate_pdf.startswith(b"%PDF"):
        raise ValueError("compact client composition requires a valid gate PDF")

    base = PdfReader(io.BytesIO(base_pdf))
    from nico.pdf_cap_failure_diagnostics import record_pdf_boundary
    record_pdf_boundary('composer_input', base_pdf, pages=len(base.pages))
    review = _optional_pdf_reader(review_pdf, label="review companion")
    ci_boundary = _optional_pdf_reader(ci_boundary_pdf, label="CI/CD boundary")
    human_evidence = _optional_pdf_reader(human_evidence_pdf, label="human evidence")
    register = PdfReader(io.BytesIO(register_pdf))
    gate = PdfReader(io.BytesIO(gate_pdf))
    if ((coverage_page is None) != (coverage_receipt is None)
            or coverage_receipt is not None and (type(coverage_receipt) is not list or coverage_receipt)):
        raise ValueError("generated_coverage_composer_receipt_invalid")
    coverage, coverage_digest = None, None
    if coverage_page is not None:
        from nico.generated_coverage_pdf_boundary_v1 import render_selected_coverage_page

        coverage_digest, coverage_pdf = render_selected_coverage_page(coverage_page)
        coverage = _optional_pdf_reader(coverage_pdf, label="verified source coverage")
        if coverage is None or len(coverage.pages) != 1:
            raise ValueError("generated_coverage_composer_page_count_invalid")

    retained = _retained_primary_pages(base, ci_boundary)

    register_and_gate_count = len(register.pages) + len(gate.pages)
    review_count = len(review.pages) if review is not None else 0
    ci_boundary_count = len(ci_boundary.pages) if ci_boundary is not None else 0
    required_review_count = review_count
    required_ci_boundary_count = ci_boundary_count
    reserved_count = (
        register_and_gate_count
        + required_review_count
        + required_ci_boundary_count
        + (len(human_evidence.pages) if human_evidence is not None else 0)
        + int(coverage is not None)
    )
    from nico.report_delivery_timing_v1 import record_report_delivery_failure_reason
    from nico.pdf_cap_failure_diagnostics import attach_pdf_cap_diagnostic
    retained_before_reflow = len(retained)

    def cap_error(message: str, reason: str, reflow_attempted: bool) -> ValueError:
        return attach_pdf_cap_diagnostic(ValueError(message), reason=reason,
            reflow_attempted=reflow_attempted, counts={
                "page_limit": page_limit, "base_pages": len(base.pages),
                "retained_body_pages_before_reflow": retained_before_reflow,
                "retained_body_pages_after_reflow": len(retained),
                "register_pages": len(register.pages), "gate_pages": len(gate.pages),
                "review_pages": review_count, "ci_boundary_pages": ci_boundary_count,
                "verified_coverage_pages": int(coverage is not None),
                "human_evidence_pages": len(human_evidence.pages) if human_evidence is not None else 0,
                "required_pages": reserved_count, "total_pages": len(retained) + reserved_count,
            })

    if page_limit is not None and reserved_count > page_limit:
        record_report_delivery_failure_reason("pdf_required_pages_limit")
        raise cap_error(
            "client-ready PDF required pages exceed the "
            f"{page_limit}-page boundary", "pdf_required_pages_limit", False,
        )

    total_page_count = len(retained) + reserved_count
    reflow_threshold = 60 if page_limit is None else page_limit
    if total_page_count > reflow_threshold:
        # Preserve the existing small-report layout and avoid unnecessary reflow.
        # This threshold triggers optional lossless cleanup, never rejection:
        # ordinary reports may still exceed it after composition.
        from nico.comprehensive_pdf_reflow_v1 import compact_sparse_stage_pages
        body = PdfWriter()
        for page in retained:
            body.add_page(page)
        buffer = io.BytesIO()
        body.write(buffer)
        compacted, _proof = compact_sparse_stage_pages(buffer.getvalue())
        retained = list(PdfReader(io.BytesIO(compacted)).pages)
        total_page_count = len(retained) + reserved_count
    if page_limit is not None and total_page_count > page_limit:
        record_report_delivery_failure_reason("pdf_total_pages_limit")
        raise cap_error(
            "client-ready PDF cannot preserve every primary and required page within "
            f"the {page_limit}-page boundary: {total_page_count}", "pdf_total_pages_limit", True,
        )

    selected_review_pages = list(review.pages) if review is not None else []
    if review is not None and len(selected_review_pages) != required_review_count:
        raise ValueError(
            "client-ready PDF cannot preserve the complete Comprehensive review companion "
            "without losing required pages"
        )

    selected_ci_boundary_pages = (
        list(ci_boundary.pages) if ci_boundary is not None else []
    )
    if len(selected_ci_boundary_pages) != required_ci_boundary_count:
        raise ValueError(
            "client-ready PDF cannot preserve the complete CI/CD boundary "
            "without losing required pages"
        )

    writer = PdfWriter()
    for page in retained:
        writer.add_page(page)
    for page in selected_ci_boundary_pages:
        writer.add_page(page)
    for page in selected_review_pages:
        writer.add_page(page)
    coverage_first_page = None
    if coverage is not None:
        from nico.generated_coverage_pdf_boundary_v1 import mark_selected_coverage_page

        coverage_first_page = len(writer.pages) + 1
        mark_selected_coverage_page(writer, coverage.pages[0], projection_sha256=coverage_digest)
    if human_evidence is not None:
        for page in human_evidence.pages:
            writer.add_page(page)
    for page in register.pages:
        writer.add_page(page)
    for page in gate.pages:
        writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    pdf = output.getvalue()
    page_count = len(PdfReader(io.BytesIO(pdf)).pages)
    if page_limit is not None and page_count > page_limit:
        record_report_delivery_failure_reason("pdf_output_pages_limit")
        raise ValueError(
            f"client-ready PDF exceeds the {page_limit}-page boundary: {page_count}"
        )
    if coverage_first_page is not None:
        from nico.generated_coverage_pdf_boundary_v1 import verify_composed_coverage_page

        coverage_receipt.append(verify_composed_coverage_page(
            pdf, coverage_page, first_page=coverage_first_page,
        ))
    return pdf


def review_bundle_sections(
    base_pdf: bytes,
    register_pdf: bytes,
    gate_pdf: bytes,
    *,
    review_pdf: bytes,
    ci_boundary_pdf: bytes,
    human_evidence_pdf: bytes | None = None,
) -> list[tuple[str, bytes]]:
    """Bound and select required client pages before any family construction."""
    from nico import ordinary_review_bundle_v2 as bundle

    components = [("primary", base_pdf), ("ci_boundary", ci_boundary_pdf),
                  ("review_companion", review_pdf)]
    if human_evidence_pdf is not None:
        components.append(("human_evidence", human_evidence_pdf))
    components.extend([("finding_register", register_pdf), ("acceptance_gate", gate_pdf)])
    if any(not isinstance(data, bytes) for _, data in components):
        raise ValueError("bundle_required_component_missing")
    if sum(len(data) for _, data in components) > bundle.MAX_BYTES:
        raise ValueError("bundle_byte_limit")
    readers = {name: bundle._reader(data) for name, data in components}
    if sum(len(reader.pages) for reader in readers.values()) > bundle.MAX_SOURCE_PAGES:
        raise ValueError("bundle_page_limit")
    retained = _retained_primary_pages(readers["primary"], readers["ci_boundary"])
    writer = PdfWriter()
    for page in retained:
        writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    return [("primary", output.getvalue()), *components[1:]]


def compose_review_bundle(
    identity: dict[str, str], base_pdf: bytes, register_pdf: bytes, gate_pdf: bytes,
    *, review_pdf: bytes, ci_boundary_pdf: bytes, human_evidence_pdf: bytes | None = None,
) -> dict[str, Any]:
    """Explicit v2 composition; never an implicit v1 error fallback."""
    from nico import ordinary_review_bundle_v2 as bundle
    sections = review_bundle_sections(base_pdf, register_pdf, gate_pdf,
        review_pdf=review_pdf, ci_boundary_pdf=ci_boundary_pdf,
        human_evidence_pdf=human_evidence_pdf)
    return bundle.build_review_bundle(identity, sections)


__all__ = [
    "CORE_REVIEW_COMPANION_PAGES",
    "VERSION",
    "compose_compact_client_pdf",
    "compose_review_bundle",
]
