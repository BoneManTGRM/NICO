from __future__ import annotations

from nico.report_preview_labels_v1 import stage_preview_labels

import base64
import hashlib
import html
import io
import json
import re
from nico.report_json_copy import deepcopy
from datetime import UTC, datetime
from typing import Any, Callable, Iterable

VERSION = "nico.comprehensive_report_package.v2.1"

_STAGE_TITLES = {
    "authorization_and_scope": "Authorization and Scope",
    "immutable_repository_snapshot": "Immutable Repository Snapshot",
    "repository_and_delivery_evidence": "Repository and Delivery Evidence",
    "dependency_security_static_analysis": "Dependency, Security, and Static Analysis",
    "ci_cd_architecture_complexity_velocity": "CI/CD, Architecture, Complexity, and Velocity",
    "evidence_reconciliation_and_scoring": "Evidence Reconciliation and Scoring",
    "decision_report_generation": "Core Decision Report",
    "deep_scanner_triage": "Deep Scanner Triage",
    "functional_qa": "Functional QA",
    "platform_parity": "Platform Parity",
    "deployment_and_infrastructure": "Deployment and Infrastructure",
    "architecture_and_data_flow": "Architecture and Data Flow",
    "developer_delivery_process": "Developer Delivery Process",
    "stakeholder_and_business_alignment": "Stakeholder and Business Alignment",
    "requirements_traceability": "Requirements Traceability",
    "historical_trends_and_change_failure": "Historical Trends and Change Failure",
    "six_month_roadmap": "Six-Month Roadmap",
    "staffing_sequencing_and_cost": "Staffing, Sequencing, and Cost",
    "risk_reduction_and_executive_briefing": "Risk Reduction and Executive Briefing",
    "final_comprehensive_report_generation": "Final Comprehensive Report",
    "cross_format_truth_verification": "Cross-Format Truth Verification",
    "human_review_request": "Human Review Request",
    "client_acceptance_pending": "Client Acceptance Pending",
}

_CHAPTERS = (
    (
        "Evidence Foundation",
        {
            "authorization_and_scope",
            "immutable_repository_snapshot",
            "repository_and_delivery_evidence",
            "dependency_security_static_analysis",
            "ci_cd_architecture_complexity_velocity",
            "evidence_reconciliation_and_scoring",
            "decision_report_generation",
        },
    ),
    (
        "Deep Technical Diligence",
        {
            "deep_scanner_triage",
            "functional_qa",
            "platform_parity",
            "deployment_and_infrastructure",
            "architecture_and_data_flow",
            "developer_delivery_process",
        },
    ),
    (
        "Business and Delivery Context",
        {
            "stakeholder_and_business_alignment",
            "requirements_traceability",
            "historical_trends_and_change_failure",
        },
    ),
    (
        "Roadmap, Resourcing, and Decision",
        {
            "six_month_roadmap",
            "staffing_sequencing_and_cost",
            "risk_reduction_and_executive_briefing",
        },
    ),
    (
        "Integrity and Acceptance",
        {
            "cross_format_truth_verification",
            "human_review_request",
            "client_acceptance_pending",
        },
    ),
)

_IGNORED_DETAIL_KEYS = {
    "stage_id",
    "status",
    "message",
    "summary",
    "run_id",
    "repository",
    "commit_sha",
    "evidence_ledger_id",
    "customer_id",
    "project_id",
    "human_review_required",
    "client_delivery_allowed",
    "report_package",
    "reports",
    "assessment",
    "pdf_base64",
    "markdown",
    "html",
    "scanner_results",
    "stage_results",
    "provider_access_evidence",
}


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(value: Any, limit: int = 1200) -> str:
    normalized = " ".join(str(value or "").split())
    return normalized if len(normalized) <= limit else normalized[: limit - 3].rstrip() + "..."


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {
            str(key): _safe(item)
            for key, item in value.items()
            if str(key) not in {"pdf_base64", "html", "markdown"}
        }
    if isinstance(value, (list, tuple, set)):
        return [_safe(item) for item in value]
    return _text(value)


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        _safe(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _flatten(
    value: Any,
    *,
    prefix: str = "",
    depth: int = 0,
    maximum: int = 120,
) -> list[str]:
    if depth > 5:
        return []
    output: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in _IGNORED_DETAIL_KEYS:
                continue
            label = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(item, (dict, list, tuple)):
                output.extend(_flatten(item, prefix=label, depth=depth + 1, maximum=maximum))
            elif item not in (None, ""):
                output.append(f"{label}: {_text(item, 700)}")
            if len(output) >= maximum:
                break
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            label = f"{prefix}[{index}]" if prefix else str(index + 1)
            if isinstance(item, (dict, list, tuple)):
                output.extend(_flatten(item, prefix=label, depth=depth + 1, maximum=maximum))
            elif item not in (None, ""):
                output.append(f"{label}: {_text(item, 700)}")
            if len(output) >= maximum:
                break
    elif value not in (None, ""):
        output.append(f"{prefix}: {_text(value, 700)}" if prefix else _text(value, 700))
    return output[:maximum]


def _dedupe(values: Iterable[str], limit: int = 120) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _text(value, 900)
        key = normalized.casefold()
        if not normalized or key in seen:
            continue
        seen.add(key)
        output.append(normalized)
        if len(output) >= limit:
            break
    return output


def _flatten_client_literals(
    value: Any,
    *,
    prefix: str = "",
    depth: int = 0,
    maximum: int = 120,
) -> list[str]:
    """Flatten client-evidence structure without rewriting scalar literals."""

    from nico.comprehensive_engagement_metadata_v1 import _literal

    if depth > 5:
        return []
    output: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in _IGNORED_DETAIL_KEYS:
                continue
            label = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(item, (dict, list, tuple)):
                output.extend(
                    _flatten_client_literals(
                        item,
                        prefix=label,
                        depth=depth + 1,
                        maximum=maximum,
                    )
                )
            elif item not in (None, ""):
                literal = _literal(item, 6000)
                output.append(f"{label}: {literal}")
            if len(output) >= maximum:
                break
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            label = f"{prefix}[{index}]" if prefix else str(index + 1)
            if isinstance(item, (dict, list, tuple)):
                output.extend(
                    _flatten_client_literals(
                        item,
                        prefix=label,
                        depth=depth + 1,
                        maximum=maximum,
                    )
                )
            elif item not in (None, ""):
                literal = _literal(item, 6000)
                output.append(f"{label}: {literal}" if prefix else literal)
            if len(output) >= maximum:
                break
    elif value not in (None, ""):
        literal = _literal(value, 6000)
        output.append(f"{prefix}: {literal}" if prefix else literal)
    return output[:maximum]


def _dedupe_client_literals(
    values: Iterable[str], limit: int = 120
) -> list[str]:
    """Bound and deduplicate exact client-evidence strings without normalization."""

    from nico.comprehensive_engagement_metadata_v1 import _literal

    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        literal = _literal(value, 6000)
        key = literal.casefold()
        if not literal or key in seen:
            continue
        seen.add(key)
        output.append(literal)
        if len(output) >= limit:
            break
    return output


def _stage_summary(stage_id: str, result: dict[str, Any]) -> dict[str, Any]:
    client_literal_stage = (
        stage_id == "client_evidence_summary"
        or stage_id.startswith("client_human_evidence_")
    )
    flatten = _flatten_client_literals if client_literal_stage else _flatten
    dedupe = _dedupe_client_literals if client_literal_stage else _dedupe
    structured_fields = {"architecture_policy_conformance_v1", "source_function_conformance_v1", "source_observation", "structured_tables", "profile_coverage", "source_indicator_paths", "source_indicator_identity", "source_indicator_state", "execution_limit"}
    def without_structured(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: without_structured(item) for key, item in value.items() if key not in structured_fields}
        if isinstance(value, list):
            return [without_structured(item) for item in value]
        return value
    evidence = result.get("evidence") if isinstance(result.get("evidence"), dict) else {}
    retained_structure = {key: deepcopy(evidence[key]) for key in structured_fields if key in evidence}
    if stage_id == "developer_delivery_process":
        retained_structure.update({key: deepcopy(evidence[key]) for key in (
            "commits_returned", "pull_requests_returned", "jobs_observed") if key in evidence})
    complexity = result.get("complexity_evidence")
    if isinstance(complexity, dict) and isinstance(complexity.get("profile_coverage"), dict):
        retained_structure.setdefault("profile_coverage", deepcopy(complexity["profile_coverage"]))
    evidence_lines = flatten(without_structured(result.get("evidence")), maximum=80)
    provider_access_lines = (
        _dedupe(result.get("provider_access_evidence") or [], 80)
        if stage_id == "repository_and_delivery_evidence"
        else []
    )
    structured_details = flatten(
        {
            key: without_structured(value)
            for key, value in result.items()
            if key not in _IGNORED_DETAIL_KEYS and key not in {"evidence", "findings", "unavailable", "unavailable_data_notes", "assessment_dimensions"}
        },
        maximum=80,
    )
    findings = _dedupe(result.get("findings") or [], 50)
    unavailable = dedupe(
        result.get("unavailable_data_notes") or result.get("unavailable") or [],
        50,
    )
    dimensions = result.get("assessment_dimensions")
    status = _text(result.get("status") or "unknown", 40).lower()
    if isinstance(dimensions, dict):
        coverage = dimensions.get("substantive_coverage")
        if coverage in {"not_assessed", "partial", "unavailable"}:
            status = coverage
        if dimensions.get("execution_status") == "complete":
            coverage_note = {
                "not_assessed": "This section was not assessed; automated processing is not assessment evidence.",
                "partial": "This section was only partially assessed; automated processing does not establish full coverage.",
                "unavailable": "Assessment evidence for this section was unavailable; automated processing does not establish coverage.",
            }.get(status)
            evidence_lines.insert(0, coverage_note or "Processing complete; assessment coverage and specialist review are reported separately.")
    return {
        "stage_id": stage_id,
        "title": _STAGE_TITLES.get(stage_id, stage_id.replace("_", " ").title()),
        "status": status,
        "summary": _text(
            result.get("summary") or result.get("message") or "Stage evidence was recorded.",
            1600,
        ),
        "evidence": dedupe([*provider_access_lines, *evidence_lines, *structured_details], 140),
        "findings": findings,
        "unavailable": unavailable,
        **retained_structure,
        **(
            {"assessment_dimensions": deepcopy(result["assessment_dimensions"])}
            if isinstance(result.get("assessment_dimensions"), dict) else {}
        ),
    }


_SOURCE_COPY_ES = {
    "Observation ID": "Identificador de observación",
    "Column": "Columna", "Source excerpt": "Fragmento del código fuente",
    "Source-risk observations": "Observaciones de riesgo del código fuente",
    "Retained source-risk observations": "Observaciones de riesgo del código fuente conservadas",
    "Reported source-risk observations": "Observaciones de riesgo del código fuente reportadas",
    "Retained observation records": "Registros de observaciones conservados",
    "Excluded non-production observations": "Observaciones excluidas por no ser de producción",
    "Observation record retention complete": "Conservación completa de registros de observaciones",
    "Repository revision": "Revisión del repositorio",
    "Observation revision matches assessment": "La revisión de las observaciones coincide con la evaluación",
    "Rule": "Regla", "Classification": "Clasificación", "Disposition": "Disposición",
    "source_observation": "Observación del código fuente",
    "excluded_non_production_observation": "Observación excluida por no ser de producción",
    "not_dispositioned": "Sin disposición",
    "Authorization and repository access evidence": "Evidencia de autorización y acceso al repositorio",
    "Requester authorization attestation": "Declaración de autorización del solicitante",
    "Repository access mode": "Modalidad de acceso al repositorio",
    "Provider credential used": "Credencial del proveedor utilizada",
    "Independent NICO verification of ownership or third-party permission": "Verificación independiente de NICO de propiedad o permiso de terceros",
    "confirmed": "Confirmada",
    "not_established": "No establecida",
    "anonymous_public": "Público anónimo",
    "authenticated_read_only": "Autenticado de solo lectura",
    "unknown": "Desconocida",
    "Eligible-source analysis coverage (%)": "Cobertura de análisis del código elegible (%)",
    "Eligible-source coverage fraction": "Fracción de cobertura del código elegible",
    "Not applicable": "No aplica", "Not verified": "Sin verificar",
    "Observed supported-source coverage fraction": "Fracción de cobertura del código compatible observado",
    "Known file paths in configured priority order, then sorted eligible paths, within unchanged file and byte limits.": "Rutas conocidas en el orden de prioridad configurado y después rutas elegibles ordenadas, dentro de los límites existentes de archivos y bytes.",
    "Bounded API priority paths followed by sorted eligible paths; exact-SHA archive sources in sorted path order within existing archive file and byte limits. Overlapping paths are counted once.": "Rutas prioritarias de la API acotada seguidas de rutas elegibles ordenadas; código del archivo del SHA exacto en orden de ruta dentro de sus límites existentes de archivos y bytes. Cada ruta coincidente se cuenta una vez.",
    "Observed source components": "Componentes observados en el código",
    "Python architecture source sample": "Muestra de código Python para arquitectura",
    "Python source files observed in the sample": "Archivos de código Python observados en la muestra",
    "Sampled Python files parsed": "Archivos Python de la muestra analizados sintácticamente",
    "Sampled Python files not parsed": "Archivos Python de la muestra no analizados sintácticamente",
    "Static Python import observations": "Observaciones estáticas de importaciones de Python",
    "Repository inventory proven complete by this sample": "La muestra demuestra un inventario completo del repositorio",
    "Import targets resolved by this sample": "Destinos de importación resueltos por la muestra",
    "Architecture grade computed from this sample": "Puntuación de arquitectura calculada con la muestra",
    "Source interactions and potential boundaries": "Interacciones del código y límites potenciales",
    "Declared infrastructure": "Infraestructura declarada",
    "Source": "Fuente", "Kind": "Tipo", "Language": "Lenguaje",
    "Operation": "Operación", "Target": "Destino", "Potential boundary": "Límite potencial", "Line": "Línea",
    "Declaration": "Declaración", "Runtime verified": "Ejecución verificada",
    "Bounded profile coverage": "Cobertura del perfil acotado", "Measure": "Medida", "Value": "Valor",
    "Complexity analyzed across observed supported source": "Complejidad analizada en todo el código compatible observado",
    "Production-scope files analyzed for complexity": "Archivos del ámbito de producción analizados por complejidad",
    "First-party CI test files analyzed for complexity": "Archivos de pruebas de CI propios analizados por complejidad",
    "Combined distinct files analyzed for complexity": "Archivos distintos analizados por complejidad en ambos ámbitos",
    "Observed supported files not analyzed for complexity": "Archivos compatibles observados sin análisis de complejidad",
    "Combined observed-source complexity coverage (%)": "Cobertura combinada de complejidad del código observado (%)",
    "Combined complexity evidence unavailable": "Evidencia combinada de complejidad no disponible",
    "CI tests executed by this measurement": "Pruebas de CI ejecutadas por esta medición",
    "Changes production-complexity scoring": "Modifica la puntuación de complejidad de producción",
    "Original NICO reference files analyzed": "Archivos de referencia originales de NICO analizados",
    "Original NICO reference coverage (%)": "Cobertura de la referencia original de NICO (%)",
    "99% target met on original NICO reference": "Se alcanzó la meta del 99 % en la referencia original de NICO",
    "99% target met on current observed source": "Se alcanzó la meta del 99 % en el código observado actual",
    "Analyzed files added outside the original reference": "Archivos analizados añadidos fuera de la referencia original",
    "Original NICO reference comparison unavailable": "Comparación con la referencia original de NICO no disponible",
    "First-party CI Python syntax (not a test run)": "Sintaxis de Python en CI propio (sin ejecutar pruebas)",
    "Regular tracked Python files matching the CI pattern": "Archivos regulares de Python versionados que coinciden con el patrón de CI",
    "Files examined for syntax": "Archivos examinados para verificar la sintaxis",
    "Files parsed successfully": "Archivos analizados sintácticamente",
    "Files the Python parser could not parse": "Archivos que el analizador de Python no pudo procesar",
    "Files outside the per-file limit": "Archivos que superan el límite por archivo",
    "Files outside the collection budget": "Archivos fuera del presupuesto de recopilación",
    "Files unavailable or not reached": "Archivos no disponibles o no examinados",
    "Full CI syntax population examined": "Se examinó toda la población de sintaxis de CI",
    "CI syntax evidence unavailable": "No hay evidencia de sintaxis de CI disponible",
    "Included in production complexity coverage": "Incluido en la cobertura de complejidad de producción",
    "Inventory complete": "Inventario completo", "Observed source files": "Archivos de código observados",
    "Eligible source files": "Archivos de código elegibles", "Sampled eligible source files": "Archivos elegibles muestreados",
    "Analyzed source files": "Archivos de código analizados", "Excluded source files": "Archivos de código excluidos",
    "Unsampled eligible with size limit recorded": "Elegibles sin muestrear con límite de tamaño registrado",
    "Unsampled eligible with unavailable source recorded": "Elegibles sin muestrear con código no disponible registrado",
    "Unsampled eligible with archive budget limit recorded": "Elegibles sin muestrear con límite del archivo registrado",
    "Unsampled eligible with Git acquisition limit recorded": "Elegibles sin muestrear con límite de adquisición Git registrado",
    "Unsampled eligible without a retained reason": "Elegibles sin muestrear sin motivo conservado",
    "Unsampled eligible source files": "Archivos elegibles sin muestrear", "Unavailable profile files": "Archivos del perfil no disponibles",
    "Whole supported-source coverage (%)": "Cobertura de todo el código de lenguajes admitidos (%)",
    "File limit": "Límite de archivos", "Per-file byte limit": "Límite de bytes por archivo",
    "Selection method": "Método de selección", "Archive total byte limit": "Límite total de bytes del archivo de código",
    "Unavailable source paths": "Rutas de código no disponibles", "Unanalyzed sampled source paths": "Rutas muestreadas sin analizar",
    "source_module": "módulo de código", "import": "importación", "http_call": "llamada HTTP",
    "storage_call": "llamada de almacenamiento", "process_call": "llamada de proceso", "route_declaration": "declaración de ruta",
    "declared_container_configuration": "configuración declarada de contenedor",
    "declared_provider_configuration": "configuración declarada de proveedor", "declared_deployment_manifest": "manifiesto declarado de despliegue",
    "outbound_network_destination_unresolved": "destino de red saliente sin resolver",
    "storage_target_and_access_policy_unresolved": "destino y permisos de almacenamiento sin resolver",
    "child_process_privilege_boundary_unresolved": "privilegios del proceso hijo sin resolver",
    "incoming_request_authorization_unverified": "autorización de solicitudes entrantes sin verificar",
}


_SOURCE_COPY_EN = {
    "source_observation": "Source observation",
    "excluded_non_production_observation": "Excluded non-production observation",
    "not_dispositioned": "Not dispositioned",
    "source_module": "Source module",
    "import": "Import",
    "http_call": "HTTP call",
    "storage_call": "Storage call",
    "process_call": "Process call",
    "route_declaration": "Route declaration",
    "declared_container_configuration": "Declared container configuration",
    "declared_provider_configuration": "Declared provider configuration",
    "declared_deployment_manifest": "Declared deployment manifest",
    "outbound_network_destination_unresolved": "Outbound network destination unresolved",
    "storage_target_and_access_policy_unresolved": "Storage target and access policy unresolved",
    "child_process_privilege_boundary_unresolved": "Child process privilege boundary unresolved",
    "incoming_request_authorization_unverified": "Incoming request authorization unverified"
}


def _source_cell(value: Any, *, spanish: bool) -> str:
    if value is None:
        return "No evaluado" if spanish else "Not assessed"
    if isinstance(value, bool):
        return ("Sí" if value else "No") if spanish else ("Yes" if value else "No")
    text = str(value)
    if spanish:
        from nico.architecture_policy_conformance_v1 import COPY_ES as POLICY_ES
        if text in POLICY_ES:
            return POLICY_ES[text]
        from nico.comprehensive_spanish_function_measurement_copy_v1 import translate_function_measurement_copy
        authored = translate_function_measurement_copy(text)
        if authored is not None:
            return authored
        from nico.comprehensive_coverage_reconciliation_v1 import COPY_ES
        if text in COPY_ES:
            return COPY_ES[text]
    return (_SOURCE_COPY_ES if spanish else _SOURCE_COPY_EN).get(text, text)


def _source_tables(stage: dict[str, Any]) -> list[dict[str, Any]]:
    from nico.report_source_coverage_display_v1 import source_coverage_fraction, source_coverage_percentage
    # Existing table rows are read-only for presentation; only the container is extended.
    tables = list(stage.get("structured_tables") or [])
    observations = stage.get("source_risk_observation_summary")
    if isinstance(observations, dict) and observations:
        tables.append({"title": "Source-risk observations", "columns": ["Measure", "Value"],
            "rows": [[label, observations.get(key)] for label, key in (
                ("Reported source-risk observations", "reported_count"),
                ("Retained observation records", "retained_record_count"),
                ("Excluded non-production observations", "excluded_non_production_count"),
                ("Observation record retention complete", "record_retention_complete"),
                ("Repository revision", "repository_revision"),
                ("Observation revision matches assessment", "revision_match"),
            )]})
        records = [record for record in stage.get("source_risk_observations") or [] if isinstance(record, dict)]
        for record in records:
            # Vertical detail rows preserve long identities/evidence without
            # compressing nine unrelated fields into narrow PDF columns.
            tables.append({"title": "Retained source-risk observations",
                "columns": ["Measure", "Value"],
                "literal_value_labels": {"Observation ID", "Source", "Rule", "Source excerpt", "Repository revision"},
                "rows": [[label, record.get(field)] for label, field in (
                    ("Observation ID", "observation_id"), ("Source", "path"),
                    ("Line", "line"), ("Column", "column"), ("Rule", "rule_id"),
                    ("Source excerpt", "source_excerpt"),
                    ("Repository revision", "repository_revision"),
                    ("Observation revision matches assessment", "revision_match"),
                    ("Classification", "semantic_class"), ("Disposition", "disposition_state"),
                )]})
    coverage = stage.get("profile_coverage")
    if isinstance(coverage, dict) and coverage:
        fields = [
            ("Inventory complete", "inventory_complete"), ("Observed source files", "observed_source_files"),
            ("Eligible source files", "eligible_source_files"), ("Sampled eligible source files", "sampled_eligible_source_files"),
            ("Analyzed source files", "analyzed_source_files"), ("Excluded source files", "complexity_excluded_source_files"),
            ("Unsampled eligible source files", "unsampled_eligible_source_files"), ("Unavailable profile files", "unavailable_profile_files"),
            ("File limit", "file_limit"), ("Per-file byte limit", "per_file_byte_limit"),
            ("Selection method", "selection_method"),
        ]
        reconciliation = stage.get("coverage_reconciliation") or {}
        from nico.comprehensive_coverage_reconciliation_v1 import VERSION as COVERAGE_RECONCILIATION_VERSION
        tables.append({"title": "Bounded profile coverage", "columns": ["Measure", "Value"],
                       "rows": [[label, (reconciliation.get("unavailable_file_path_count")
                                         if key == "unavailable_profile_files" and reconciliation.get("version") == COVERAGE_RECONCILIATION_VERSION
                                         else coverage.get(key))] for label, key in fields]})
        tables[-1]["rows"].extend([
            ["Whole supported-source coverage (%)", source_coverage_percentage(
                coverage, "observed_source_files", "whole_repository_coverage_percent")],
            ["Eligible-source analysis coverage (%)", source_coverage_percentage(
                coverage, "eligible_source_files", "eligible_source_coverage_percent")],
            ["Eligible-source coverage fraction", source_coverage_fraction(coverage, "eligible_source_files")],
            ["Observed supported-source coverage fraction", source_coverage_fraction(coverage, "observed_source_files")],
        ])
        # Legacy retained reports have no disposition contract. Once present,
        # reject inconsistent evidence rather than silently dropping these rows
        # from either language's copy of the report.
        if "unsampled_eligible_dispositions" in coverage:
            dispositions = coverage["unsampled_eligible_dispositions"]
            english = [
                ("Unsampled eligible with size limit recorded", "size_limit_recorded"),
                ("Unsampled eligible with unavailable source recorded", "unavailability_recorded"),
                ("Unsampled eligible with archive budget limit recorded", "archive_limit_recorded"),
                ("Unsampled eligible with Git acquisition limit recorded", "exact_git_limit_recorded"),
                ("Unsampled eligible without a retained reason", "reason_not_retained"),
            ]
            keys = {key for _label, key in english}
            if not isinstance(dispositions, dict) or dispositions.keys() != keys:
                raise ValueError("profile_unsampled_disposition_schema_mismatch")
            values = [dispositions[key] for _label, key in english]
            observed, eligible, sampled, analyzed, unsampled, excluded = (
                coverage.get(key) for key in (
                    "observed_source_files", "eligible_source_files", "sampled_eligible_source_files",
                    "analyzed_source_files", "unsampled_eligible_source_files", "complexity_excluded_source_files",
                )
            )
            if not all(type(value) is int and value >= 0 for value in
                       (*values, observed, eligible, sampled, analyzed, unsampled, excluded)):
                raise ValueError("profile_unsampled_disposition_count_invalid")
            if not (analyzed <= sampled <= eligible <= observed
                    and eligible - sampled == unsampled == sum(values)
                    and observed - eligible == excluded):
                raise ValueError("profile_unsampled_disposition_count_mismatch")
            tables[-1]["rows"].extend([[label, value] for (label, _key), value in zip(english, values)])
        archive_limits = (coverage.get("collection_limits") or {}).get("exact_sha_archive") or {}
        if archive_limits:
            tables[-1]["rows"].append(["Archive total byte limit", archive_limits.get("total_byte_limit")])
        ci_syntax = coverage.get("first_party_ci_syntax")
        if isinstance(ci_syntax, dict):
            metric = ci_syntax.get("python_syntax_measurement")
            labels = (
                ("Regular tracked Python files matching the CI pattern", "eligible_files"),
                ("Files examined for syntax", "syntax_examined_files"),
                ("Files parsed successfully", "syntax_parsed_files"),
                ("Files the Python parser could not parse", "syntax_not_parsed_files"),
                ("Files outside the per-file limit", "size_limit_skips"),
                ("Files outside the collection budget", "budget_skips"),
                ("Files unavailable or not reached", "unavailable_or_not_reached_files"),
            )
            title = "First-party CI Python syntax (not a test run)"
            ci_rows = [["CI syntax evidence unavailable", True]]
            if ci_syntax.get("status") == "eligible_population_verified" and isinstance(metric, dict):
                values = [metric.get(key) for _label, key in labels]
                if all(type(value) is int and value >= 0 for value in values):
                    eligible, examined, parsed, unparsed, large, capped, unavailable = values
                    if (type(ci_syntax.get("eligible_files")) is int
                            and ci_syntax["eligible_files"] == eligible
                            and examined == parsed + unparsed
                            and eligible == examined + large + capped + unavailable
                            and metric.get("complete") is (eligible > 0 and examined == eligible)
                            and ci_syntax.get("analysis_observed") is (examined > 0)
                            and metric.get("tests_executed") is False
                            and metric.get("counts_toward_production_complexity") is False):
                        ci_rows = [[label, value] for (label, _key), value in zip(labels, values)]
                        ci_rows.extend([["Full CI syntax population examined", eligible > 0 and examined == eligible],
                                        ["Included in production complexity coverage", False]])
            tables.append({"title": title, "columns": ["Measure", "Value"], "rows": ci_rows})
        combined = coverage.get("combined_source_complexity_coverage")
        if isinstance(combined, dict):
            from nico.combined_source_complexity_coverage_v1 import _digest
            title = "Complexity analyzed across observed supported source"
            rows = [["Combined complexity evidence unavailable", True]]
            keys = ("observed_supported_files", "production_complexity_files",
                    "first_party_ci_test_complexity_files", "combined_analyzed_files", "combined_unanalyzed_files")
            counts = [combined.get(key) for key in keys]
            if (combined.get("artifact_schema") == "nico.combined-source-complexity-coverage.v1"
                    and all(type(value) is int and value >= 0 for value in counts)
                    and combined.get("tests_executed") is False
                    and combined.get("affects_production_score") is False):
                total, production, tests, analyzed, missing = counts
                if (total == coverage.get("observed_source_files") and production == coverage.get("analyzed_source_files")
                        and total > 0 and analyzed == production + tests and total == analyzed + missing
                        and combined.get("combined_percent") == round(100 * analyzed / total, 2)
                        and combined.get("meets_99_percent") is (100 * analyzed >= 99 * total)
                        and combined.get("evidence_sha256") == _digest(
                            {key: value for key, value in combined.items() if key != "evidence_sha256"})):
                    rows = [
                        ["Production-scope files analyzed for complexity", production],
                        ["First-party CI test files analyzed for complexity", tests],
                        ["Combined distinct files analyzed for complexity", f"{analyzed} / {total}"],
                        ["Observed supported files not analyzed for complexity", missing],
                        ["Combined observed-source complexity coverage (%)", combined["combined_percent"]],
                        ["99% target met on current observed source", 100 * analyzed >= 99 * total],
                        ["CI tests executed by this measurement", False],
                        ["Changes production-complexity scoring", False],
                    ]
                    original = combined.get("original_nico_cohort")
                    if isinstance(original, dict):
                        base = original.get("baseline_supported_files")
                        old_analyzed = original.get("original_paths_analyzed")
                        outside = original.get("analyzed_current_paths_outside_original_cohort")
                        if (type(base) is int and base == 3087
                                and type(old_analyzed) is int and 0 <= old_analyzed <= base
                                and type(outside) is int and outside >= 0
                                and analyzed == old_analyzed + outside
                                and original.get("original_percent") == round(100 * old_analyzed / base, 2)
                                and original.get("original_meets_99_percent") is (100 * old_analyzed >= 99 * base)):
                            rows.extend([
                                ["Original NICO reference files analyzed", f"{old_analyzed} / {base}"],
                                ["Original NICO reference coverage (%)", original["original_percent"]],
                                ["99% target met on original NICO reference", 100 * old_analyzed >= 99 * base],
                                ["Analyzed files added outside the original reference", outside],
                            ])
                        else:
                            rows.append(["Original NICO reference comparison unavailable", True])
            tables.append({"title": title, "columns": ["Measure", "Value"], "rows": rows})
        for title, key in [("Unavailable source paths", "unavailable_paths"), ("Unanalyzed sampled source paths", "sampled_unanalyzed_source_paths")]:
            if coverage.get(key):
                tables.append({"title": title, "columns": ["Source"], "rows": [[path] for path in coverage[key]]})
    from nico.comprehensive_coverage_reconciliation_v1 import coverage_reconciliation_table
    reconciliation = coverage_reconciliation_table(stage)
    if reconciliation:
        tables.append(reconciliation)
    return [table for table in tables if isinstance(table, dict) and table.get("columns") and isinstance(table.get("rows"), list)]



def _source_presentation_stages(stages: Any) -> list[dict[str, Any]]:
    """Keep the complete source projection independent of native stage order.

    Deployment repeats a subset of the same hash-bound architecture observation.
    Select the richer projection before deduplication so an earlier deployment
    stage cannot erase components, interactions, or profile coverage.
    """
    result: list[dict[str, Any]] = []
    indices: dict[str, int] = {}
    table_counts: list[int] = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        table_count = len(_source_tables(stage))
        if not table_count:
            continue
        observation = stage.get("source_observation") or {}
        digest = str(observation.get("observation_sha256") or "")
        if digest and digest in indices:
            index = indices[digest]
            if table_count > table_counts[index]:
                result[index] = stage
                table_counts[index] = table_count
            continue
        if digest:
            indices[digest] = len(result)
        result.append(stage)
        table_counts.append(table_count)
    # A coverage-only repository stage can repeat the architecture profile without
    # carrying its observation digest. Deduplicate the complete retained profile,
    # including paths and limits, rather than a heading or displayed row subset.
    # Prefer attaching it to the source observation regardless of stage order.
    coverage_owner: dict[str, int] = {}
    # Only top-level coverage keys are removed; preserve canonical nested evidence.
    projected = [dict(stage) for stage in result]
    for index, stage in enumerate(projected):
        coverage = stage.get("profile_coverage")
        if not isinstance(coverage, dict) or not coverage:
            continue
        key = _canonical_hash(coverage)
        if key not in coverage_owner:
            coverage_owner[key] = index
        elif stage.get("source_observation") and not projected[coverage_owner[key]].get("source_observation"):
            projected[coverage_owner[key]].pop("profile_coverage", None)
            coverage_owner[key] = index
        else:
            stage.pop("profile_coverage", None)
    return [stage for stage in projected if _source_tables(stage)]


def _source_markdown(stage: dict[str, Any], *, spanish: bool) -> list[str]:
    lines: list[str] = []
    for table in _source_tables(stage):
        columns = table["columns"]
        rows = table["rows"]
        def cell(value: Any, literal: bool = False) -> str:
            return html.escape(str(value) if literal else _source_cell(value, spanish=spanish), quote=False).replace("|", "&#124;").replace("\n", " ")
        lines += ["", "#### " + cell(table["title"]), "", "| " + " | ".join(cell(value) for value in columns) + " |",
                  "| " + " | ".join("---" for _ in columns) + " |"]
        lines += ["| " + " | ".join(cell(value, literal=column in {"Source", "Target"} or (column == "Value" and row[0] in table.get("literal_value_labels", ()) and value is not None)) for column, value in zip(columns, row)) + " |" for row in rows]
        lines += [
            (f"Se muestran las {len(rows)} filas completas." if spanish else
             f"Showing all {len(rows)} rows in full.")]
    observed = stage.get("source_observation")
    if isinstance(observed, dict):
        label = "SHA-256 de la observación" if spanish else "Observation SHA-256"
        lines += ["", f"{label}: {observed.get('observation_sha256', '')}",
                  ("Las declaraciones del código no verifican la topología en ejecución. Los hashes corresponden al texto observado, no a bytes originales conservados." if spanish else
                   "Source declarations do not verify runtime topology. Hashes identify observed text, not retained original file bytes.")]
    return lines


def _source_pdf_tables(stage: dict[str, Any], *, spanish: bool, width: float, row_limit: int = 24) -> list[Any]:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import CondPageBreak, Paragraph, Spacer, Table, TableStyle

    from nico.comprehensive_source_table_presentation_v1 import source_table_summary

    cell_style = ParagraphStyle("SourceEvidenceCell", fontName="Helvetica", fontSize=7.1, leading=9.0)
    title_style = ParagraphStyle("SourceEvidenceTitle", parent=cell_style, fontName="Helvetica-Bold", fontSize=8.2, leading=10.0, spaceBefore=5, spaceAfter=3, keepWithNext=True)
    def cell(value: Any, heading: bool = False, literal: bool = False, preview: bool = False) -> Any:
        text = str(value) if literal else _source_cell(value, spanish=spanish)
        if preview:
            # Presentation only: keep long paths/cells within the preview budget.
            # Full values and their original order remain bound by the table hash.
            text = " ".join(text.split())
            if len(text) > 80:
                text = text[:79] + "…"
        return Paragraph(html.escape(text), title_style if heading else cell_style)
    flowables: list[Any] = []
    observed = stage.get("source_observation")
    if isinstance(observed, dict):
        label = "SHA-256 de la observación" if spanish else "Observation SHA-256"
        reference = cell(f"{label}: {observed.get('observation_sha256', '')}")
        reference.keepWithNext = True
        flowables.append(reference)
    # Only original structured source tables use the large-inventory summary.
    # Generated coverage, provenance and limitation tables retain every PDF row.
    structured_count = sum(
        1 for table in stage.get("structured_tables") or []
        if isinstance(table, dict) and table.get("columns") and isinstance(table.get("rows"), list)
    )
    for table_index, table in enumerate(_source_tables(stage)):
        rows = table["rows"]
        total_rows = len(rows)
        columns = table["columns"]
        summary = source_table_summary(table) if table_index < structured_count else None
        if summary is not None:
            flowables.append(cell(table["title"], True))
            row_label = "Filas completas conservadas" if spanish else "Complete retained rows"
            digest_label = "SHA-256 de la tabla completa" if spanish else "Complete table SHA-256"
            flowables.append(cell(f"{row_label}: {summary['row_count']}", literal=True))
            flowables.append(cell(f"{digest_label}: {summary['sha256']}", literal=True))
            flowables.append(cell(summary["reference_token"], literal=True))
            disclosure = (
                "Este PDF presenta una vista previa en el orden original. Las demás filas se omiten del PDF. "
                "Las celdas que terminan en … están truncadas a 80 caracteres. Todas las filas, columnas y valores, sin abreviar, "
                "se conservan en el JSON de evidencia canónica de esta misma edición. El hash vincula el "
                "título, las columnas y las filas completas en su orden original; no establece verificación "
                "en ejecución, aprobación humana ni autorización de entrega."
                if spanish else
                "This PDF presents a preview in original order. Remaining rows are omitted from the PDF. "
                "Cells ending in … are truncated to 80 characters. Every complete row, column and value is retained "
                "in this same edition's canonical evidence JSON. The hash binds the title, columns and "
                "complete rows in their original order; it does not establish runtime verification, "
                "human approval or delivery authorization."
            )
            flowables += [cell(disclosure, literal=True), Spacer(1, 5)]
            preview_count = 24 if table["title"] == "Source interactions and potential boundaries" else 15
            rows = rows[:preview_count]
        # row_limit bounds each layout batch, not the substantive evidence retained.
        # Existing report page, byte and process-time limits remain unchanged.
        batch_size = max(1, row_limit)
        for offset in range(0, max(1, len(rows)), batch_size):
            batch = rows[offset:offset + batch_size]
            end = offset + len(batch)
            heading = table["title"]
            if offset:
                heading = _source_cell(heading, spanish=spanish) + (" (continuación)" if spanish else " (continued)")
            batch_heading = cell(heading, True) if summary is None or offset else None
            values = [[cell(value) for value in columns]] + [
                [cell(value, preview=summary is not None, literal=column in {"Source", "Target"} or (column == "Value" and row[0] in table.get("literal_value_labels", ()) and value is not None)) for column, value in zip(columns, row)]
                for row in batch
            ]
            narrative_rows = []
            if columns == ["Measure", "Value"] and summary is None:
                for row_index, row in enumerate(batch, 1):
                    if row[0] in {"Limitations", "Policy scope and limitations"}:
                        # Keep the complete label and prose together across the full
                        # table width rather than wasting half the row on its label.
                        values[row_index] = [cell(_source_cell(row[0], spanish=spanish) + ": " +
                                                  _source_cell(row[1], spanish=spanish), literal=True), ""]
                        narrative_rows.append(row_index)
            if summary is not None:
                note_text = (f"Vista previa: filas {offset + 1}–{end}; se muestran {len(rows)} de {total_rows} filas." if spanish else
                             f"Preview: rows {offset + 1}–{end}; showing {len(rows)} of {total_rows} rows.")
            elif len(rows) <= batch_size:
                note_text = (f"Se muestran las {len(rows)} filas completas." if spanish else
                             f"Showing all {len(rows)} rows in full.")
            else:
                note_text = (f"Se muestran las filas {offset + 1}–{end} de {len(rows)}." if spanish else
                             f"Showing rows {offset + 1}–{end} of {len(rows)}.")
                note_text += ((" La tabla continúa a continuación." if spanish else " The table continues below.")
                              if end < len(rows) else (" Fin de la tabla completa." if spanish else " End of complete table."))
            values.append([cell(note_text)] + [""] * (len(columns) - 1))
            rendered = Table(values, colWidths=[width / len(columns)] * len(columns), repeatRows=1,
                             splitInRow=1, hAlign="LEFT")
            rendered.setStyle(TableStyle([("SPAN", (0, row), (-1, row)) for row in narrative_rows]))
            rendered.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                ("GRID", (0, 0), (-1, -2), .3, colors.HexColor("#94a3b8")),
                ("SPAN", (0, -1), (-1, -1)),
                ("NOSPLIT", (0, -2), (-1, -1)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            if batch_heading is not None:
                # keepWithNext groups the heading with the entire table batch,
                # wasting the remaining frame even though Table can split rows.
                # Reserve only a real header and first data row (plus the note
                # when it is the last row's NOSPLIT partner), then allow splitting.
                batch_heading.keepWithNext = False
                heading_height = batch_heading.wrap(width, 100000)[1]
                rendered.wrap(width, 100000)
                first_rows = 3 if len(batch) <= 1 else 2
                start_height = (heading_height + batch_heading.getSpaceBefore()
                                + batch_heading.getSpaceAfter()
                                + sum(rendered._rowHeights[:first_rows]))
                flowables += [CondPageBreak(start_height), batch_heading]
            flowables += [rendered, Spacer(1, 5)]
    return flowables


def _assessment(stage_results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    scoring = stage_results.get("evidence_reconciliation_and_scoring") or {}
    assessment = scoring.get("assessment")
    if isinstance(assessment, dict):
        return deepcopy(assessment)
    return {
        "status": "not_scored",
        "executive_summary": "A canonical technical score was not available. The report retains stage evidence and requires human review.",
        "maturity_signal": {"level": "Pending", "score": None},
        "sections": [],
        "unavailable_data_notes": [
            "Canonical scoring evidence was unavailable at report-generation time."
        ],
        "human_review_required": True,
        "client_ready": False,
    }


def _decision_summary(
    identity: dict[str, Any],
    assessment: dict[str, Any],
    stages: list[dict[str, Any]],
) -> str:
    maturity = assessment.get("maturity_signal") if isinstance(assessment.get("maturity_signal"), dict) else {}
    level = _text(maturity.get("level") or "Pending", 80)
    score = maturity.get("presented_score", maturity.get("score"))
    score_text = f"{int(score)}/100" if isinstance(score, (int, float)) else "not scored"
    limited = sum(bool(item["unavailable"]) for item in stages)
    blocked = [
        item["title"]
        for item in stages
        if item["status"] in {"blocked", "failed", "unavailable", "timed_out"}
    ]
    boundary = (
        f"{len(blocked)} stage(s) remain blocked or unavailable: {', '.join(blocked[:4])}."
        if blocked
        else "Every automated stage represented in this package completed without a terminal execution failure."
    )
    from nico.comprehensive_score_assurance_ledger_v45 import assurance_headline
    assurance = (assurance_headline(assessment, spanish=str(identity.get("report_language") or "").startswith("es"))
        if assessment.get("source_security_assurance") else "")
    return (
        f"NICO completed a native Comprehensive Technical Assessment for {_text(identity.get('repository'))} "
        f"at immutable commit {_text(identity.get('commit_sha'))}. The evidence-bound maturity signal is "
        f"{level} ({score_text}). {assurance} {limited} stage(s) disclose unavailable or limited evidence. {boundary} "
        "The package is a review-gated draft: automated evidence and recommendations are not client approval or delivery authorization."
    )


def _constraints(
    assessment: dict[str, Any],
    stages: list[dict[str, Any]],
    limit: int = 20,
) -> list[str]:
    values: list[str] = []
    for item in assessment.get("sections") or []:
        if not isinstance(item, dict):
            continue
        label = _text(item.get("label") or item.get("id"), 140)
        values.extend(f"{label}: {_text(value, 700)}" for value in item.get("findings") or [])
        values.extend(
            f"{label} — unavailable: {_text(value, 700)}"
            for value in item.get("unavailable") or []
        )
    for stage in stages:
        values.extend(f"{stage['title']}: {value}" for value in stage["findings"])
        values.extend(
            f"{stage['title']} — unavailable: {value}"
            for value in stage["unavailable"]
        )
    values.extend(
        f"Assessment-wide: {_text(value, 700)}"
        for value in assessment.get("unavailable_data_notes") or []
    )
    return _dedupe(values, limit)


def _chapter_stages(
    stages: list[dict[str, Any]],
    stage_ids: set[str],
) -> list[dict[str, Any]]:
    return [stage for stage in stages if stage["stage_id"] in stage_ids]


def _markdown(
    identity: dict[str, Any],
    assessment: dict[str, Any],
    stages: list[dict[str, Any]],
    generated_at: str,
    *,
    localize_presentation: Callable[[str], str] | None = None,
) -> str:
    def localized(value: str) -> str:
        return localize_presentation(value) if localize_presentation else value

    maturity = assessment.get("maturity_signal") if isinstance(assessment.get("maturity_signal"), dict) else {}
    score = maturity.get("presented_score", maturity.get("score"))
    score_text = f"{int(score)}/100" if isinstance(score, (int, float)) else localized("NOT SCORED")
    adjusted_score = maturity.get("evidence_readiness_score")
    adjusted_score_text = f"{adjusted_score}/100" if isinstance(adjusted_score, (int, float)) else localized("Pending")
    constraints = _constraints(assessment, stages)
    from nico.comprehensive_engagement_metadata_v1 import (
        _literal,
        markdown_literal_markup,
    )

    display_lines = []
    for label, key in (
        ("Client display name", "customer_name"),
        ("Project display name", "project_name"),
        ("Primary technical contact", "primary_technical_contact"),
        ("Access method", "access_method"),
        ("Authorized scope", "authorized_scope"),
    ):
        value = _literal(
            identity.get(key),
            {
                "customer_name": 180,
                "project_name": 180,
                "primary_technical_contact": 600,
                "access_method": 1200,
                "authorized_scope": 4000,
            }[key],
        )
        if value:
            display_lines.append(
                f"{localized(label)}: {markdown_literal_markup(value, 4000)}"
            )
    lines = [
        f"# {localized('NICO Comprehensive Technical Assessment')} — {_text(identity.get('repository'))}",
        "",
        f"{localized('Generated')}: {generated_at}",
        f"{localized('Service ID')}: comprehensive",
        f"{localized('Run ID')}: {_text(identity.get('run_id'))}",
        f"{localized('Immutable commit SHA')}: {_text(identity.get('commit_sha'))}",
        f"{localized('Evidence ledger ID')}: {_text(identity.get('evidence_ledger_id'))}",
        f"{localized('Customer scope')}: {_text(identity.get('customer_id'))}",
        f"{localized('Project scope')}: {_text(identity.get('project_id'))}",
        *display_lines,
        "",
        f"## {localized('Executive Decision Brief')}",
        localized(_decision_summary(identity, assessment, stages)),
        "",
        f"## {localized('Decision Boundary')}",
        localized("Human review is required. Client delivery is blocked. Missing evidence is disclosed and is never converted into a passing claim."),
        "",
        f"## {localized('Canonical Maturity Signal')}",
        f"- {localized('Level')}: {localized(_text(maturity.get('level') or 'Pending'))}",
        f"- {localized('Presented score')}: {score_text}",
        f"- {localized('Evidence-adjusted technical score')}: {adjusted_score_text}",
        "",
        localized("This weighted signal of assessed repository controls does not establish operational readiness, exhaustive coverage, independent professional review, or deployment safety."),
        "",
        f"## {localized('Technical Scorecard')}",
    ]
    from nico.report_score_explanation import score_explanation
    lines += [f"**{localized('Technical-to-adjusted score explanation')}**",
              *[f"- {markdown_literal_markup(line, len(line))}"
                for line in score_explanation(assessment, localized)], ""]
    sections = assessment.get("sections") if isinstance(assessment.get("sections"), list) else []
    if sections:
        for item in sections:
            if not isinstance(item, dict):
                continue
            section_score = item.get("presented_score", item.get("score"))
            score_label = (
                f"{int(section_score)}/100"
                if isinstance(section_score, (int, float))
                else localized("NOT SCORED")
            )
            status = _text(item.get("presented_status") or item.get("status") or "unknown").upper()
            lines.append(
                f"- **{_text(item.get('label') or item.get('id'))}** — {localized(status)} — {score_label}"
            )
    else:
        lines.append(f"- {localized('Canonical scorecard unavailable; see the evidence limitations below.')}")

    lines += ["", f"## {localized('Priority Constraints and Risks')}"]
    lines.extend(f"- {localized(item)}" for item in constraints)
    if not constraints:
        lines.append(f"- {localized('No retained material constraint was available beyond the human-review boundary.')}")

    for chapter, stage_ids in _CHAPTERS:
        selected = _chapter_stages(stages, stage_ids)
        if not selected:
            continue
        lines += ["", f"## {localized(chapter)}"]
        for stage in selected:
            stage_id = str(stage.get("stage_id") or "")
            client_literal_stage = (
                stage_id == "client_evidence_summary"
                or stage_id.startswith("client_human_evidence_")
            )
            lines += [
                "",
                f"### {stage['title']} — {localized(stage['status'].upper())}",
                stage["summary"],
                *stage_preview_labels(stage, assessment, spanish=localize_presentation is not None),
                "",
                f"{localized('Evidence')}:",
            ]
            lines.extend(
                (
                    f"- {markdown_literal_markup(item, 6000)}"
                    if client_literal_stage
                    else f"- {item}"
                    for item in stage["evidence"]
                ),
            )
            if not stage["evidence"]:
                lines.append(f"- {localized('No structured evidence line was retained for this stage.')}")
            lines.extend(_source_markdown(stage, spanish=localize_presentation is not None))
            if stage["findings"]:
                lines += ["", f"{localized('Findings')}:"] + [f"- {item}" for item in stage["findings"]]
            if stage["unavailable"]:
                lines += ["", f"{localized('Unavailable or limited evidence')}:"] + [
                    (
                        f"- {markdown_literal_markup(item, 6000)}"
                        if client_literal_stage
                        else f"- {item}"
                    )
                    for item in stage["unavailable"]
                ]

    unmatched = [
        stage
        for stage in stages
        if not any(stage["stage_id"] in stage_ids for _, stage_ids in _CHAPTERS)
    ]
    if unmatched:
        lines += ["", f"## {localized('Additional Recorded Stages')}"]
        for stage in unmatched:
            stage_id = str(stage.get("stage_id") or "")
            client_literal_stage = (
                stage_id == "client_evidence_summary"
                or stage_id.startswith("client_human_evidence_")
            )
            lines += [
                "",
                f"### {stage['title']} — {localized(stage['status'].upper())}",
                stage["summary"],
                *stage_preview_labels(stage, assessment, spanish=localize_presentation is not None),
            ]
            lines.extend(
                (
                    f"- {markdown_literal_markup(item, 6000)}"
                    if client_literal_stage
                    else f"- {item}"
                )
                for item in stage["evidence"]
            )
            lines.extend(_source_markdown(stage, spanish=localize_presentation is not None))
            if stage_id == "review_required_candidate_register":
                lines.extend(f"- {item}" for item in stage["findings"])

    unavailable = _dedupe(assessment.get("unavailable_data_notes") or [], 50)
    lines += [
        "",
        f"## {localized('Assessment-Wide Limitations')}",
        *(
            [f"- {item}" for item in unavailable]
            or [f"- {localized('No assessment-wide limitation was recorded beyond stage-level disclosures.')}"]
        ),
        "",
        f"## {localized('Human Review Checklist')}",
        f"- [ ] {localized('Verify repository, run, commit, ledger, customer, and project identities.')}",
        f"- [ ] {localized('Review every failed, timed-out, unavailable, and triage-required analyzer result.')}",
        f"- [ ] {localized('Confirm the scorecard matches the evidence and all report formats.')}",
        f"- [ ] {localized('Validate business context, requirements, roadmap, staffing, and cost assumptions.')}",
        f"- [ ] {localized('Approve or reject the exact immutable report package before any client delivery.')}",
        "",
        f"## {localized('Delivery Status')}",
        f"**{localized('DRAFT — HUMAN REVIEW REQUIRED — CLIENT DELIVERY NOT AUTHORIZED')}**",
        "",
    ]
    return "\n".join(lines).strip() + "\n"


def _semantic_html(markdown: str, title: str) -> str:
    blocks: list[str] = []
    list_items: list[str] = []
    table_lines: list[str] = []
    lifecycle_boundary: str | None = None
    literal_span = re.compile(
        r'<span data-nico-client-literal="true">.*?</span>'
    )

    def inline(value: str) -> str:
        """Escape Markdown text while admitting only our inert client-literal span."""

        output: list[str] = []
        cursor = 0
        for match in literal_span.finditer(value):
            output.append(html.escape(value[cursor : match.start()]))
            candidate = match.group(0)
            inner = candidate.removeprefix(
                '<span data-nico-client-literal="true">'
            ).removesuffix("</span>")
            if "<" in inner.replace("<br/>", "") or ">" in inner.replace(
                "<br/>", ""
            ):
                output.append(html.escape(candidate))
            else:
                output.append(candidate)
            cursor = match.end()
        output.append(html.escape(value[cursor:]))
        return "".join(output)

    def flush_list() -> None:
        nonlocal list_items
        if list_items:
            blocks.append("<ul>" + "".join(list_items) + "</ul>")
            list_items = []

    def flush_table() -> None:
        nonlocal table_lines
        if not table_lines:
            return
        rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table_lines]
        if len(rows) >= 2 and all(re.fullmatch(r":?-{3,}:?", cell) for cell in rows[1]):
            escaped = lambda cell: html.escape(html.unescape(cell))
            header = "".join(f'<th scope="col">{escaped(cell)}</th>' for cell in rows[0])
            body_rows = "".join("<tr>" + "".join(f"<td>{escaped(cell)}</td>" for cell in row) + "</tr>" for row in rows[2:])
            blocks.append(f'<div class="source-table"><table><thead><tr>{header}</tr></thead><tbody>{body_rows}</tbody></table></div>')
        else:
            blocks.extend(f"<p>{html.escape(line)}</p>" for line in table_lines)
        table_lines = []

    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("|") and line.endswith("|"):
            flush_list()
            table_lines.append(line)
            continue
        flush_table()
        if not line:
            flush_list()
            continue
        if line.startswith("#### "):
            flush_list()
            blocks.append(f"<h4>{inline(line[5:])}</h4>")
        elif line.startswith("### "):
            flush_list()
            blocks.append(f"<h3>{inline(line[4:])}</h3>")
        elif line.startswith("## "):
            flush_list()
            blocks.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "):
            flush_list()
            blocks.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("- [ ] "):
            list_items.append(f"<li class=\"check\">☐ {inline(line[6:])}</li>")
        elif line.startswith("- "):
            list_items.append(f"<li>{inline(line[2:])}</li>")
        elif line.startswith("**") and line.endswith("**"):
            flush_list()
            lifecycle_boundary = line.strip("*")
            blocks.append(
                f"<p class=\"warning\">{html.escape(lifecycle_boundary)}</p>"
            )
        else:
            flush_list()
            blocks.append(f"<p>{inline(line)}</p>")
    flush_list()
    flush_table()
    body = "".join(blocks)
    badge = (
        f'<span class="badge">{html.escape(lifecycle_boundary)}</span>'
        if lifecycle_boundary is not None
        else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>
:root{{color-scheme:dark}}body{{margin:0;background:#071124;color:#dbeafe;font:16px/1.6 Inter,system-ui,sans-serif}}main{{max-width:1080px;margin:0 auto;padding:42px 22px 80px}}header{{padding:30px;border:1px solid #274060;border-radius:24px;background:#0d1a31;margin-bottom:24px}}header h1{{margin:0;color:#fff;font-size:clamp(28px,5vw,48px)}}.badge{{display:inline-block;margin-top:14px;padding:8px 12px;border:1px solid #f59e0b;border-radius:999px;color:#fde68a;background:#4a2406;font-weight:800}}article{{padding:26px;border:1px solid #274060;border-radius:24px;background:#0b172c}}h1{{color:#fff;line-height:1.08}}h2{{margin-top:34px;padding-top:24px;border-top:1px solid #274060;color:#7dd3fc}}h3{{margin-top:26px;color:#e0f2fe}}p{{color:#cbd5e1}}ul{{padding-left:24px}}li{{margin:7px 0;color:#cbd5e1}}p,li{{white-space:break-spaces;overflow-wrap:anywhere}}.check{{list-style:none;margin-left:-22px}}.warning{{padding:16px;border:1px solid #f59e0b;border-radius:14px;background:#4a2406;color:#fde68a;font-weight:800;letter-spacing:.02em}}
.source-table{{overflow-x:auto;max-width:100%}}table{{width:100%;border-collapse:collapse;table-layout:fixed}}th,td{{border:1px solid #475569;padding:6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}}th{{background:#0c4a6e}}</style></head><body><main><header><h1>{html.escape(title)}</h1>{badge}</header><article>{body}</article></main></body></html>"""


def _scorecard_pdf_table(
    sections: list[Any], *, width: float, localized: Callable[[str], str],
) -> Any:
    """Wrap complete scorecard cells inside the available PDF frame."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Table, TableStyle

    cell = ParagraphStyle("ScorecardCell", fontName="Helvetica", fontSize=9,
                          leading=12, textColor=colors.HexColor("#334155"))
    header = ParagraphStyle("ScorecardHeader", parent=cell, fontName="Helvetica-Bold",
                            textColor=colors.white)

    def text(value: Any) -> str:
        # Paragraph handles wrapping, including long unbroken identifiers. Do not
        # shorten statuses or summaries to make the table fit a cosmetic budget.
        return " ".join(str(value if value is not None else "").split())

    rows = [[localized(label) for label in ("Control", "Status", "Score", "Summary")]]
    for item in sections:
        if not isinstance(item, dict):
            continue
        score = item.get("presented_score", item.get("score"))
        rows.append([
            text(item.get("label") or item.get("id")),
            localized(text(item.get("presented_status") or item.get("status") or "unknown").upper()),
            localized(f"{int(score)}/100" if isinstance(score, (int, float)) else "NOT SCORED"),
            text(item.get("summary")),
        ])
    if len(rows) == 1:
        rows.append([localized("Canonical scoring"), localized("PENDING"),
                     localized("NOT SCORED"), localized("No canonical section scorecard was available.")])
    paragraphs = [[Paragraph(html.escape(value), header if index == 0 else cell)
                   for value in row] for index, row in enumerate(rows)]
    from reportlab.pdfbase.pdfmetrics import stringWidth
    column_widths = [width * fraction for fraction in (.23, .23, .11, .43)]
    # Keep authored score words intact (notably Spanish PUNTUACIÓN) at 9pt.
    # Only borrow the necessary space from the already-flowing summary column.
    score_word_width = max(
        stringWidth(word, style.fontName, style.fontSize)
        for label, style in ((localized("Score"), header), (localized("NOT SCORED"), cell))
        for word in label.split()
    )
    extra = max(0, score_word_width + 10.1 - column_widths[2])
    column_widths[2] += extra
    column_widths[3] -= extra
    table = Table(paragraphs, colWidths=column_widths,
                  repeatRows=1, splitInRow=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0c4a6e")),
        ("GRID", (0, 0), (-1, -1), .35, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def _pdf(
    identity: dict[str, Any],
    assessment: dict[str, Any],
    stages: list[dict[str, Any]],
    generated_at: str,
    *,
    localize_presentation: Callable[[str], str] | None = None,
) -> tuple[str | None, str | None, int]:
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import (
            KeepTogether,
            PageBreak,
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except Exception as exc:  # pragma: no cover
        return None, f"PDF export unavailable: {type(exc).__name__}", 0

    buffer = io.BytesIO()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "Title",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=28,
        leading=32,
        textColor=colors.HexColor("#0f172a"),
        alignment=TA_CENTER,
        spaceAfter=16,
    )
    subtitle = ParagraphStyle(
        "Subtitle",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=12,
        leading=17,
        textColor=colors.HexColor("#334155"),
        alignment=TA_CENTER,
        spaceAfter=12,
    )
    h1 = ParagraphStyle(
        "H1",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=21,
        leading=25,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=12,
        keepWithNext=1,
    )
    h2 = ParagraphStyle(
        "H2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#075985"),
        spaceBefore=8,
        spaceAfter=6,
        keepWithNext=1,
    )
    h3 = ParagraphStyle(
        "H3",
        parent=styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=8,
        spaceAfter=4,
        keepWithNext=1,
    )
    body = ParagraphStyle(
        "Body",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=9.2,
        leading=13.5,
        textColor=colors.HexColor("#334155"),
        spaceAfter=6,
    )
    small = ParagraphStyle(
        "Small",
        parent=body,
        fontSize=7.8,
        leading=10.5,
        textColor=colors.HexColor("#475569"),
        allowWidows=0,
    )
    warning = ParagraphStyle(
        "Warning",
        parent=body,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor("#92400e"),
        backColor=colors.HexColor("#fef3c7"),
        borderColor=colors.HexColor("#f59e0b"),
        borderWidth=0.8,
        borderPadding=10,
        spaceBefore=12,
        spaceAfter=12,
    )

    def p(
        value: Any,
        style: ParagraphStyle = body,
        *,
        client_literal: bool = False,
    ) -> Paragraph:
        if client_literal:
            from nico.comprehensive_engagement_metadata_v1 import reportlab_literal_markup

            rendered = reportlab_literal_markup(value, 6000)
        else:
            rendered = html.escape(_text(value, 6000))
        return Paragraph(rendered, style)

    def localized(value: str) -> str:
        return localize_presentation(value) if localize_presentation else value

    approval_boundary = localized(
        "AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED"
    )

    def bullets(
        values: Iterable[str],
        *,
        limit: int = 60,
        client_literal: bool = False,
    ) -> list[Paragraph]:
        if client_literal:
            items = [str(item) for item in values if str(item or "").strip()][:limit]
        else:
            items = [_text(item, 1000) for item in values if _text(item)][:limit]
        return [
            p(f"• {item}", small, client_literal=client_literal) for item in items
        ] or [p(localized("No structured item was retained."), small)]

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#64748b"))
        # The Spanish boundary is longer than the English copy.  At the former
        # seven-point size the exact production run identity plus that boundary
        # exceeded a letter page and clipped the delivery-state word.  A bounded
        # footer size preserves the established one-line semantic contract while
        # keeping both locale variants clear of the page-number column.
        canvas.setFont("Helvetica", 5.8)
        canvas.drawString(
            0.55 * inch,
            0.38 * inch,
            (
                f"NICO Comprehensive · {_text(identity.get('run_id'), 60)} · "
                f"{approval_boundary}"
            ),
        )
        canvas.drawRightString(7.95 * inch, 0.38 * inch, f"{localized('Page')} {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.55 * inch,
        leftMargin=0.55 * inch,
        topMargin=0.58 * inch,
        bottomMargin=0.62 * inch,
        title="NICO Comprehensive Technical Assessment",
        author="NICO",
        subject=f"Comprehensive assessment {_text(identity.get('run_id'))}",
        invariant=1,
    )

    story: list[Any] = [
        Spacer(1, 1.1 * inch),
        p(
            "NICO",
            ParagraphStyle(
                "Brand",
                parent=title_style,
                fontSize=18,
                textColor=colors.HexColor("#0284c7"),
            ),
        ),
        p(localized("Comprehensive Technical Assessment"), title_style),
        p(_text(identity.get("repository")), subtitle),
        Spacer(1, 0.3 * inch),
        p(f"{localized('Immutable commit')}: {_text(identity.get('commit_sha'))}", subtitle),
        p(f"{localized('Run ID')}: {_text(identity.get('run_id'))}", subtitle),
        p(f"{localized('Generated')}: {generated_at}", subtitle),
        Spacer(1, 0.45 * inch),
        p(approval_boundary, warning),
        PageBreak(),
        p(localized("Executive Decision Brief"), h1),
        p(localized(_decision_summary(identity, assessment, stages)), body),
        p(localized("Decision Boundary"), h2),
        p(
            localized(
                "Automated reporting does not accept findings or business assumptions. Operator approval and delivery permission are recorded separately for this edition; see its approval record. Missing evidence constrains conclusions."
            ),
            body,
        ),
    ]

    maturity = assessment.get("maturity_signal") if isinstance(assessment.get("maturity_signal"), dict) else {}
    score = maturity.get("presented_score", maturity.get("score"))
    score_text = f"{int(score)}/100" if isinstance(score, (int, float)) else "NOT SCORED"
    from nico.comprehensive_engagement_metadata_v1 import _literal

    display_metadata_supplied = any(
        _literal(identity.get(field), limit)
        for field, limit in (
            ("customer_name", 180),
            ("project_name", 180),
            ("primary_technical_contact", 600),
        )
    )
    not_supplied = localized("Not supplied")
    if display_metadata_supplied:
        customer_display = _literal(identity.get("customer_name"), 180) or not_supplied
        project_display = _literal(identity.get("project_name"), 180) or not_supplied
    else:
        # Legacy/internal packages historically display immutable scope IDs here. Keep
        # that behavior only when no display metadata was supplied at all so existing
        # canonical identity/golden contracts remain stable. Commercial engagements
        # with any display metadata use the explicit human-facing values above.
        customer_display = _text(identity.get("customer_id"), 80)
        project_display = _text(identity.get("project_id"), 80)
    identity_rows = [
        [localized("Service"), "Comprehensive", localized("Run ID"), _text(identity.get("run_id"), 80)],
        [localized("Repository"), _text(identity.get("repository"), 80), localized("Commit"), _text(identity.get("commit_sha"), 80)],
        [localized("Customer"), customer_display, localized("Project"), project_display],
        [localized("Maturity"), localized(_text(maturity.get("level") or "Pending", 80)), localized("Score"), localized(score_text)],
    ]
    identity_table = Table(
        [
            [
                p(
                    cell,
                    small,
                    client_literal=(
                        display_metadata_supplied
                        and row_index == 2
                        and column_index in {1, 3}
                    ),
                )
                for column_index, cell in enumerate(row)
            ]
            for row_index, row in enumerate(identity_rows)
        ],
        colWidths=[0.85 * inch, 2.35 * inch, 0.8 * inch, 3.5 * inch],
    )
    identity_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e0f2fe")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#e0f2fe")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story += [Spacer(1, 0.15 * inch), identity_table]

    constraints = _constraints(assessment, stages)
    decision_break = Spacer(1, 0.2 * inch) if display_metadata_supplied else PageBreak()
    story += [
        decision_break,
        p(localized("Priority Constraints and Decision Risks"), h1),
        *bullets((localized(item) for item in constraints), limit=24),
    ]

    sections = assessment.get("sections") if isinstance(assessment.get("sections"), list) else []
    scorecard_start, scorecard_end = Spacer(0, 0), Spacer(0, 0)
    scorecard_pages: dict[str, int] = {}
    def record_scorecard_page(flowable: Any) -> None:
        if flowable is scorecard_start:
            scorecard_pages["start"] = doc.page - 1
        elif flowable is scorecard_end:
            scorecard_pages["end"] = doc.page - 1
    doc.afterFlowable = record_scorecard_page
    story += [PageBreak(), scorecard_start,
              p(localized("Canonical Technical Scorecard"), h1)]
    # SimpleDocTemplate's frame reserves six points of padding at each side.
    story.append(_scorecard_pdf_table(sections, width=doc.width - 12, localized=localized))
    from nico.report_score_explanation import score_explanation
    from nico.comprehensive_engagement_metadata_v1 import reportlab_literal_markup
    # Move a page-sized explanation as a unit; KeepTogether releases oversized
    # content for normal paragraph splitting rather than shrinking or truncating.
    story.append(KeepTogether([
        p(localized("Technical-to-adjusted score explanation"), h2),
        *[Paragraph(reportlab_literal_markup(line, len(line)), body)
          for line in score_explanation(assessment, localized)],
    ]))
    story.append(scorecard_end)

    for item in sections:
        if not isinstance(item, dict):
            continue
        section_score = item.get("presented_score", item.get("score"))
        section_label = (
            f"{int(section_score)}/100"
            if isinstance(section_score, (int, float))
            else "NOT SCORED"
        )
        story += [
            PageBreak(),
            p(_text(item.get("label") or item.get("id")), h1),
            p(
                f"{localized(_text(item.get('presented_status') or item.get('status') or 'unknown').upper())} · {localized(section_label)}",
                warning if section_score is None else h2,
            ),
            p(item.get("summary") or localized("No section summary was retained."), body),
            p(localized("Evidence"), h2),
            *bullets(item.get("evidence") or [], limit=30),
        ]
        if item.get("findings"):
            story += [p(localized("Findings"), h2), *bullets(item.get("findings") or [], limit=24)]
        if item.get("unavailable"):
            story += [p(localized("Unavailable or Limited Evidence"), h2), *bullets(item.get("unavailable") or [], limit=24)]

    for chapter, stage_ids in _CHAPTERS:
        selected = _chapter_stages(stages, stage_ids)
        if not selected:
            continue
        story.append(PageBreak())
        for stage_index, stage in enumerate(selected):
            stage_id = str(stage.get("stage_id") or "")
            client_literal_stage = (
                stage_id == "client_evidence_summary"
                or stage_id.startswith("client_human_evidence_")
            )
            block: list[Any] = [
                p(f"{stage['title']} · {localized(stage['status'].upper())}", h2),
                p(stage["summary"], body),
            ]
            if stage_index == 0:
                # Keep the grouping heading inside its first section. A separate
                # heading can survive after a page-based client projection removes
                # the section that follows it.
                block.insert(0, p(localized(chapter), h1))
            # Public-provider access truth is a compact, client-critical contract:
            # provider/repository/revision, access mode, credential use, pagination,
            # source fingerprint, snapshot identity, approval boundaries, and explicit
            # capability states must remain visible in the PDF rather than being cut by
            # the generic ten-line stage preview.
            preview_limit = (
                30
                if stage_id == "repository_and_delivery_evidence"
                else 10
            )
            if (stage_id == "ci_cd_architecture_complexity_velocity"
                    and isinstance(stage.get("_retained_measurement_lines"), list)
                    and stage["_retained_measurement_lines"]):
                # Functional measurement disclosures (including missingness and
                # denominators) must survive the client appendix projection.
                preview_limit = 100
            block.extend(p(label, body) for label in stage_preview_labels(
                stage, assessment, evidence_limit=preview_limit, evidence_text_limit=1000, findings_limit=12,
                spanish=localize_presentation is not None))
            preview = stage["evidence"][:preview_limit]
            block.extend(
                bullets(
                    preview,
                    limit=preview_limit,
                    client_literal=client_literal_stage,
                )
            )
            if stage["findings"]:
                finding_bullets = bullets(stage["findings"], limit=12)
                if stage_id == "risk_reduction_and_executive_briefing":
                    finding_bullets = [KeepTogether([item]) for item in finding_bullets]
                block.extend([p(localized("Findings"), h3), *finding_bullets])
            if stage["unavailable"]:
                block.extend([p(localized("Evidence Limitations"), h3), *bullets(stage["unavailable"], limit=12)])
            story.append(KeepTogether(block))
            story.append(Spacer(1, 0.12 * inch))

    for stage in _source_presentation_stages(stages):
        story += [PageBreak(), p("Observaciones del código y cobertura del perfil" if localize_presentation else "Source Observations and Profile Coverage", h1)]
        story += _source_pdf_tables(stage, spanish=localize_presentation is not None, width=doc.width)

    story += [PageBreak(), p(localized("Evidence Appendix"), h1), p(localized("The appendix preserves full bounded stage evidence for the immutable run. It is intentionally separate from the decision-oriented body."), body)]
    for stage in stages:
        stage_id = str(stage.get("stage_id") or "")
        client_literal_stage = (
            stage_id == "client_evidence_summary"
            or stage_id.startswith("client_human_evidence_")
        )
        story += [
            PageBreak(),
            p(stage["title"], h1),
            p(f"{localized('Stage ID')}: {stage['stage_id']} · {localized('Status')}: {localized(stage['status'].upper())}", small),
            p(stage["summary"], body),
        ]
        story.extend(p(label, body) for label in stage_preview_labels(
            stage, assessment, evidence_limit=100, evidence_text_limit=1000, findings_limit=50,
            spanish=localize_presentation is not None))
        evidence_rows = [[p(f"{stage['title']} — {localized('Retained Evidence')}", h3)]]
        evidence_rows.extend([item] for item in bullets(
            stage["evidence"], limit=100, client_literal=client_literal_stage,
        ))
        briefing_findings = bool(stage["findings"] and stage_id == "risk_reduction_and_executive_briefing")
        finding_row_start = len(evidence_rows)
        if briefing_findings:
            # One repeating section heading covers evidence and recommendations.
            # Separate tables duplicate the internal-evidence marker and cause
            # compact client sanitization to discard the entire section.
            evidence_rows.append([p(localized("Findings"), h2)])
            evidence_rows.extend([item] for item in bullets(stage["findings"], limit=50))
        evidence_table = Table(evidence_rows, colWidths=[doc.width], repeatRows=1, hAlign="LEFT")
        evidence_table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        if briefing_findings:
            evidence_table.setStyle(TableStyle([
                ("TOPPADDING", (0, finding_row_start), (-1, -1), 0),
                ("BOTTOMPADDING", (0, finding_row_start), (-1, -1), 0),
            ]))
        story.append(evidence_table)
        if stage["findings"] and not briefing_findings:
            story += [p(localized("Findings"), h2), *bullets(stage["findings"], limit=50)]
        if stage["unavailable"]:
            story += [p(localized("Unavailable or Limited Evidence"), h2), *bullets(stage["unavailable"], limit=50)]

    story += [
        PageBreak(),
        p(localized("Human Review and Acceptance Gate"), h1),
        p(
            localized(
                "The automated assessment is complete and pending human approval. "
                "The following decisions remain human responsibilities:"
            ),
            body,
        ),
        *bullets(
            [
                localized("Verify the exact repository, run, commit, evidence ledger, customer, and project identities."),
                localized("Triage every failed, timed-out, unavailable, and review-required scanner result."),
                localized("Validate business context, requirements, roadmap, staffing, sequencing, and cost assumptions."),
                localized("Confirm Markdown, HTML, JSON, and PDF show the same status and score truth."),
                localized("Approve or reject the immutable report package before creating any delivery access."),
            ]
        ),
        p(approval_boundary, warning),
    ]

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    pdf_bytes = buffer.getvalue()
    # Ownership comes from the actual layout, including flowing table and
    # explanation continuations, never inferred from body text or page caps.
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, NumberObject
    reader = PdfReader(io.BytesIO(pdf_bytes))
    start, end = scorecard_pages["start"], scorecard_pages["end"]
    if not 0 <= start <= end < len(reader.pages):
        raise ValueError("scorecard layout ownership unavailable")
    writer = PdfWriter(clone_from=reader)
    for index in range(start, end + 1):
        writer.pages[index][NameObject("/NICOScorecardPage")] = NumberObject(index - start)
        writer.pages[index][NameObject("/NICOScorecardPages")] = NumberObject(end - start + 1)
    marked = io.BytesIO()
    writer.write(marked)
    pdf_bytes = marked.getvalue()
    page_count = 0
    try:
        from pypdf import PdfReader

        page_count = len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        page_count = 0
    return base64.b64encode(pdf_bytes).decode("ascii"), None, page_count


def build_comprehensive_report_package(
    *,
    identity: dict[str, Any],
    stage_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    required_identity = {
        field: _text(identity.get(field), 180)
        for field in (
            "run_id",
            "repository",
            "commit_sha",
            "evidence_ledger_id",
            "customer_id",
            "project_id",
        )
    }
    missing = [field for field, value in required_identity.items() if not value]
    if missing:
        return {
            "status": "blocked",
            "reason": "missing_report_identity:" + ",".join(missing),
            "human_review_required": True,
            "client_delivery_allowed": False,
        }
    from nico.comprehensive_engagement_metadata_v1 import _literal

    report_identity = dict(required_identity)
    for field in ("assessment_depth", "report_language"):
        value = _text(identity.get(field), 80)
        if value:
            report_identity[field] = value
    for field, limit in (
        ("customer_name", 180),
        ("project_name", 180),
        ("primary_technical_contact", 600),
        ("access_method", 1200),
        ("authorized_scope", 4000),
    ):
        value = _literal(identity.get(field), limit)
        if value:
            report_identity[field] = value

    generated_at = _now()
    ordered = [
        _stage_summary(stage_id, result)
        for stage_id, result in stage_results.items()
        if isinstance(result, dict) and stage_id != "final_comprehensive_report_generation"
    ]
    assessment = _assessment(stage_results)
    assessment["human_review_required"] = True
    assessment["client_ready"] = False
    assessment["client_delivery_allowed"] = False
    assessment["service_id"] = "comprehensive"
    assessment["repository"] = report_identity["repository"]
    assessment["commit_sha"] = report_identity["commit_sha"]
    assessment["run_id"] = report_identity["run_id"]
    assessment["executive_summary"] = _decision_summary(report_identity, assessment, ordered)

    markdown = _markdown(report_identity, assessment, ordered, generated_at)
    title = f"NICO Comprehensive Technical Assessment — {report_identity['repository']}"
    rendered_html = _semantic_html(markdown, title)
    pdf_base64, pdf_error, page_count = _pdf(report_identity, assessment, ordered, generated_at)
    pdf_bytes = base64.b64decode(pdf_base64) if pdf_base64 else b""
    report_id = f"comprehensive_report_{_canonical_hash({'identity': report_identity, 'stages': ordered})[:20]}"
    safe_repo = re.sub(r"[^A-Za-z0-9_.-]+", "-", report_identity["repository"]).strip("-") or "repository"
    filename = (
        f"nico-comprehensive-assessment-{safe_repo}-{report_identity['run_id']}-DRAFT.pdf"
    )
    canonical = {
        "service_id": "comprehensive",
        "identity": report_identity,
        "assessment": assessment,
        "stage_summaries": ordered,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }
    truth_sha = _canonical_hash(canonical)
    technical_controls = [
        item
        for item in assessment.get("sections") or []
        if isinstance(item, dict)
    ]
    quality = {
        "version": VERSION,
        "semantic_html": "<article>" in rendered_html and "<pre>" not in rendered_html,
        "comprehensive_module_count": len(ordered),
        "technical_control_count": len(technical_controls),
        "decision_oriented_body": True,
        "full_evidence_appendix": True,
        "not_scored_format_valid": "NOT SCORED/100" not in markdown,
        "mid_brand_leakage_absent": "NICO MID TECHNICAL" not in markdown.upper(),
        "human_review_required": True,
        "client_delivery_allowed": False,
    }
    complete = bool(
        pdf_base64
        and not pdf_error
        and pdf_bytes.startswith(b"%PDF")
        and quality["semantic_html"]
        and quality["not_scored_format_valid"]
        and quality["mid_brand_leakage_absent"]
    )
    return {
        "status": "complete" if complete else "blocked",
        "artifact_schema": VERSION,
        "service_id": "comprehensive",
        "report_id": report_id,
        "generated_at": generated_at,
        "assessment": assessment,
        "stage_summaries": ordered,
        "canonical_truth_sha256": truth_sha,
        "report_quality_contract": quality,
        "report_package": {
            "service_id": "comprehensive",
            "report_id": report_id,
            "markdown": markdown,
            "html": rendered_html,
            "json": canonical,
            "pdf_base64": pdf_base64,
            "pdf_error": pdf_error,
            "pdf_filename": filename,
            "pdf_sha256": hashlib.sha256(pdf_bytes).hexdigest() if pdf_bytes else "",
            "pdf_page_count": page_count,
            "canonical_truth_sha256": truth_sha,
            "report_quality_contract": quality,
            "human_review_required": True,
            "client_delivery_allowed": False,
        },
        "human_review_required": True,
        "client_delivery_allowed": False,
    }


__all__ = ["VERSION", "build_comprehensive_report_package"]
