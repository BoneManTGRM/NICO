"""Display retained measurements without deriving scores or delivery performance."""
from collections import Counter
from collections.abc import Mapping
import math
import re
from nico.source_function_measurement_report_v1 import _bound

VERSION = 'nico.retained-section-measurements.v1'
SCOPE_KEYS = ('run_id', 'repository', 'commit_sha', 'customer_id', 'project_id')
LABELS = {
    'files_analyzed': ('Files analyzed for complexity', 'Archivos analizados para complejidad', 'files'),
    'observed_source_files': ('Observed source files', 'Archivos de código observados', 'files'),
    'eligible_source_files': ('Eligible source files', 'Archivos de código elegibles', 'files'),
    'analyzed_source_files': ('Analyzed eligible source files', 'Archivos elegibles analizados', 'files'),
    'import_edges': ('Observed import edges', 'Relaciones de importación observadas', 'edges'),
    'maximum_fan_out': ('Maximum file fan-out', 'Máxima cantidad de dependencias salientes por archivo', 'edges'),
    'duplicate_line_ratio': ('Observed duplicate-line ratio', 'Proporción observada de líneas duplicadas', 'ratio'),
    'duplicate_block_groups': ('Observed duplicate block groups', 'Grupos observados de bloques duplicados', 'groups'),
    'retained_hotspots': ('Retained complexity hotspots — pending review', 'Puntos de complejidad conservados — revisión pendiente', 'entries'),
    'function_count': ('Enumerated functions', 'Funciones enumeradas', 'functions'),
    'cc_maximum': ('Maximum cyclomatic complexity', 'Complejidad ciclomática máxima', 'CC'),
    'nesting_maximum': ('Maximum nesting', 'Anidamiento máximo', 'levels'),
    'cc_measured_functions': ('Functions with measured CC', 'Funciones con complejidad ciclomática medida', 'functions'),
    'cc_missing_functions': ('Functions without measured CC', 'Funciones sin complejidad ciclomática medida', 'functions'),
    'nesting_measured_functions': ('Functions with measured nesting', 'Funciones con anidamiento medido', 'functions'),
    'nesting_missing_functions': ('Functions without measured nesting', 'Funciones sin anidamiento medido', 'functions'),
    'ci_configuration_score': ('CI configuration score — not delivery performance', 'Puntuación de configuración de CI — no es rendimiento de entrega', '/100'),
}
POPULATIONS = frozenset({'analyzed_source', 'retained_preview', 'source_inventory', 'function_observations', 'workflow_configuration'} | {f'{status}:{language}:{method}' for status in ('measured', 'partial') for language, method in (('python', 'python_ast'), ('javascript-typescript', 'typescript_compiler_ast'))})
REASONS = frozenset({'measured_score_missing', 'measured_score_invalid', 'score_input_identity_unproven', 'retained_score_input', 'score_rubric_unverified'})


def score_reason(value):
    """Do not transport arbitrary provider provenance or narrative."""
    reason = value.get('reason') if isinstance(value, Mapping) else None
    return {'reason': reason, 'source_field': 'complexity_evidence.complexity_score'} if isinstance(reason, str) and reason in REASONS else {}


def _number(value, maximum=None):
    return (type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value)
            and (maximum is None or value <= maximum))


def _scope(context, evidence):
    prior = context.get('prior_stage_results')
    snapshot_stage = prior.get('immutable_repository_snapshot') if isinstance(prior, Mapping) else None
    snapshot = snapshot_stage.get('snapshot') if isinstance(snapshot_stage, Mapping) else None
    if not isinstance(evidence, Mapping) or not isinstance(snapshot, Mapping):
        return False
    keys = ('run_id', 'repository', 'customer_id', 'project_id')
    return (all(isinstance(context.get(k), str) and context[k] and evidence.get(k) == context[k]
                and snapshot.get(k) == context[k] for k in keys)
        and evidence.get('snapshot_commit_sha') == context.get('commit_sha') == snapshot.get('commit_sha')
        and isinstance(context.get('commit_sha'), str) and re.fullmatch(r'[0-9a-f]{40}', context['commit_sha']) is not None
        and isinstance(snapshot.get('snapshot_id'), str) and bool(snapshot['snapshot_id'])
        and evidence.get('snapshot_id') == snapshot['snapshot_id']
        and ('commit_sha' not in evidence or evidence['commit_sha'] == context['commit_sha'])
        and isinstance(evidence.get('evidence_id'), str) and bool(evidence['evidence_id']))


def build_section_measurements(context, repository, complexity, sections):
    records = []
    def add(metric, value, population, validation, provenance):
        if value is not None and not _number(value, 1 if metric == 'duplicate_line_ratio' else 100 if metric == 'ci_configuration_score' else None):
            value = None
        if metric != 'duplicate_line_ratio' and value is not None and type(value) is not int:
            value = None
        records.append({'metric': metric, 'value': value, 'unit': LABELS[metric][2],
                        'population': population, 'validation': validation if value is not None else 'unavailable',
                        'commit_sha': context.get('commit_sha'), 'provenance': provenance})
    bound = _scope(context, complexity) and _scope(context, repository)
    provenance = 'complexity_evidence'  # fixed source locator, no provider text
    for field in ('files_analyzed', 'import_edges', 'maximum_fan_out'):
        add(field, complexity.get(field) if bound else None, 'analyzed_source', 'scope_bound', provenance)
    duplicate = complexity.get('duplicate_evidence') if bound else None
    for field in ('duplicate_line_ratio', 'duplicate_block_groups'):
        add(field, duplicate.get(field) if isinstance(duplicate, Mapping) else None, 'analyzed_source', 'scope_bound', provenance)
    hotspots = complexity.get('hotspots') if bound else None
    add('retained_hotspots', len(hotspots) if isinstance(hotspots, list) else None, 'retained_preview', 'pending_review', provenance)
    coverage = complexity.get('profile_coverage') if bound else None
    fields = ('observed_source_files', 'eligible_source_files', 'analyzed_source_files')
    valid_coverage = isinstance(coverage, Mapping) and all(type(coverage.get(k)) is int and coverage[k] >= 0 for k in fields)
    valid_coverage = valid_coverage and coverage['analyzed_source_files'] <= coverage['eligible_source_files'] <= coverage['observed_source_files']
    for field in fields:
        add(field, coverage[field] if valid_coverage else None, 'source_inventory', 'scope_bound', provenance + '.profile_coverage')
    try:
        measurements = _bound(context, repository, complexity) if bound else None
    except (KeyError, TypeError, ValueError, AttributeError):
        measurements = None
    if measurements:
        groups = sorted({(item['status'], item['language'], item['method']) for item in measurements['files'] if item['status'] in {'measured', 'partial'}})
        for status, language, method in groups:
            selected = [item for item in measurements['files'] if (item['status'], item['language'], item['method']) == (status, language, method)]
            population = f'{status}:{language}:{method}'
            function_count = sum(item['metrics']['function_count'] for item in selected)
            add('function_count', function_count, population, status, 'source_function_measurements')
            for dimension, metric in (('cc', 'cc_maximum'), ('nesting', 'nesting_maximum')):
                histogram = Counter()
                for item in selected:
                    histogram.update(item['metrics'][dimension]['histogram'])
                measured_count = sum(histogram.values())
                dimension_status = 'partial' if measured_count < function_count else status
                add(metric, max(map(int, histogram), default=None), population, dimension_status, 'source_function_measurements')
                add(dimension + '_measured_functions', measured_count, population, status, 'source_function_measurements')
                add(dimension + '_missing_functions', function_count - measured_count, population, status, 'source_function_measurements')
    else:
        for metric in ('function_count', 'cc_maximum', 'nesting_maximum'):
            add(metric, None, 'function_observations', 'unavailable', 'source_function_measurements')
    architecture = {'artifact_schema': VERSION, 'identity': {k: context.get(k) for k in SCOPE_KEYS}, 'records': records, 'delivery_performance_measured': False}
    records = []
    workflow = repository.get('workflow_evidence') if isinstance(repository, Mapping) else None
    ci = next((s for s in sections if s.get('id') == 'ci_cd'), {})
    ci_bound = _scope(context, repository) and isinstance(workflow, Mapping) and workflow.get('workflow_configuration_snapshot_sha') == context.get('commit_sha')
    add('ci_configuration_score', ci.get('configuration_maturity_score') if ci_bound else None, 'workflow_configuration', 'scope_bound', 'assessment.sections.ci_cd')
    delivery = {'artifact_schema': VERSION, 'identity': {k: context.get(k) for k in SCOPE_KEYS}, 'records': records, 'delivery_performance_measured': False}
    return {'architecture_debt': architecture, 'velocity_complexity': delivery}


def project_measurements(value, expected_identity=None):
    """Bound the display schema; never accept arbitrary extra provider fields."""
    if (not isinstance(value, Mapping) or value.get('artifact_schema') != VERSION
            or not isinstance(value.get('records'), list) or len(value['records']) > 64):
        return {}
    identity = value.get('identity')
    scope_matches = isinstance(identity, Mapping) and isinstance(expected_identity, Mapping) and all(
        isinstance(expected_identity.get(k), str) and bool(expected_identity[k]) and identity.get(k) == expected_identity[k]
        for k in SCOPE_KEYS)
    records = []
    positions = {}
    for row in value['records']:
        if not isinstance(row, Mapping) or not isinstance(row.get('metric'), str) or row['metric'] not in LABELS:
            continue
        metric = row['metric']; number = row.get('value')
        if number is not None and not _number(number, 1 if metric == 'duplicate_line_ratio' else 100 if metric == 'ci_configuration_score' else None):
            number = None
        if metric != 'duplicate_line_ratio' and number is not None and type(number) is not int:
            number = None
        validation = row.get('validation')
        if not isinstance(validation, str) or validation not in {'scope_bound', 'measured', 'partial', 'pending_review'}:
            number = None
        sha = row.get('commit_sha')
        if not scope_matches or sha != expected_identity.get('commit_sha') or not isinstance(sha, str) or len(sha) != 40 or any(c not in '0123456789abcdef' for c in sha):
            number = None; sha = None
        population = row.get('population')
        if not isinstance(population, str) or population not in POPULATIONS:
            population = 'unavailable'; number = None
        provenance = row.get('provenance')
        if not isinstance(provenance, str) or provenance not in {'complexity_evidence', 'complexity_evidence.profile_coverage', 'source_function_measurements', 'assessment.sections.ci_cd'}:
            provenance = 'unavailable'; number = None
        record = {'metric': metric, 'value': number, 'unit': LABELS[metric][2],
            'label_en': LABELS[metric][0], 'label_es': LABELS[metric][1],
            'population': population,
            'validation': validation if number is not None else 'unavailable', 'commit_sha': sha,
            'provenance': provenance}
        key = (metric, population)
        if key not in positions:
            positions[key] = len(records)
            records.append(record)
        elif records[positions[key]] != record:
            # Do not choose a winner between incompatible retained values.
            # The original evidence remains available; neither PDF prints a
            # conflicting number as measured.
            records[positions[key]].update(value=None, validation='unavailable',
                                           provenance='unavailable')
    return {'artifact_schema': VERSION, 'records': records, 'delivery_performance_measured': False}


REPORT_SCOPE_KEY = 'retained_measurement_report_scope'
REPORT_SCOPE_VERSION = 'nico.retained-measurement-report-scope.v1'


def report_measurement_identity(canonical):
    """Validate the original scope against its exact client-display projection.

    Only identity cleanup creates this context, before changing display IDs.
    Never recover identity from measurement envelopes or accept a verified flag.
    Historical artifacts without the context retain exact-identity validation.
    """
    current = canonical.get('identity')
    if REPORT_SCOPE_KEY not in canonical:
        return current
    context = canonical[REPORT_SCOPE_KEY]
    original = context.get('identity') if isinstance(context, Mapping) else None
    if (not isinstance(context, Mapping) or context.get('artifact_schema') != REPORT_SCOPE_VERSION
            or not isinstance(original, Mapping) or not isinstance(current, Mapping)
            or not all(isinstance(original.get(k), str) and original[k] for k in SCOPE_KEYS)):
        return None
    from nico.comprehensive_human_review_package_cleanup_v1 import _client_identity
    projected = {k: _client_identity(original[k]) if k in {'customer_id', 'project_id'} else original[k]
                 for k in SCOPE_KEYS}
    if any(projected[k] != current.get(k) for k in SCOPE_KEYS):
        return None
    return {k: original[k] for k in SCOPE_KEYS}


def require_requester_measurement_claims(canonical):
    """Check retained claims before sealing an existing assessment for a requester."""
    from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
    from nico.comprehensive_decision_grade_model_v5 import SECTION_SCORE_FIELDS, UNMEASURED_CONTROLS
    from nico.repository_profile_coverage_v1 import source_coverage_metrics

    assessment = canonical.get("assessment") or {}
    for section in assessment.get("sections") or []:
        section_ids = {section.get("id"), section.get("section_id")}
        if section_ids & UNMEASURED_CONTROLS:
            # This path has neither a calibrated architecture rubric nor measured delivery speed.
            if any(section.get(key) is not None for key in (
                    *SECTION_SCORE_FIELDS, "architecture_grade", "delivery_speed_score", "weighted_contribution")):
                raise ValueError("requester_report_unverified_section_score")
            unscored = {"", "not scored", "unscored", "unverified", "not assessed", "unavailable",
                        "n/a", "sin puntuación", "sin verificar", "no evaluado", "no disponible"}
            for key in ("score_status", "score_band", "score_band_label", "technical_score_display"):
                value = section.get(key)
                if value is not None and str(value).strip().replace("_", " ").casefold() not in unscored:
                    raise ValueError("requester_report_unverified_section_score")
            if section.get("directly_scored") is True or section.get("exclude_from_maturity") is False:
                raise ValueError("requester_report_unverified_section_score")
            # These are exact legacy producer claims that may remain in the
            # printed section even when a newer producer strips score aliases.
            for key in ("summary", "score_rationale", "evidence", "evidence_full", "findings", "unavailable"):
                content = section.get(key) or []
                for line in [content] if isinstance(content, str) else content:
                    if not isinstance(line, str):
                        continue
                    if (re.search(r"(?:Architecture and technical-debt score|Puntuación de arquitectura y deuda técnica)\s*:\s*\d+(?:[.,]\d+)?\s*/\s*100", line, re.I)
                            or line.startswith(("The delivery-capacity score is 60%", "La puntuación de capacidad de entrega se compone de un 60"))):
                        raise ValueError("requester_report_unverified_section_score")

    for model in (canonical, assessment):
        for row in model.get("scoring_weights") or []:
            if {row.get("id"), row.get("section_id")} & UNMEASURED_CONTROLS:
                if row.get("included") is not False or any(row.get(key) is not None
                        for key in ("technical_score", "weighted_contribution")):
                    raise ValueError("requester_report_unverified_section_weight")

    profile_digests = set()
    for stage in canonical.get("stage_summaries") or []:
        profile = stage.get("profile_coverage")
        if not isinstance(profile, Mapping):
            continue
        metrics = source_coverage_metrics(profile)
        digest = canonical_sha256(metrics)
        # An incomplete or malformed profile can still retain one valid count.
        # Preserve those counts and their declared scope when comparing copies.
        population = {key: profile[key] for key in ("analyzed_source_files", "eligible_source_files",
                      "observed_source_files", "inventory_complete") if key in profile}
        population["coverage_denominator_scope"] = profile.get("coverage_denominator_scope", "complete_source_inventory")
        profile_digests.add(canonical_sha256(population))
        if "coverage_metrics" in profile and canonical_sha256(profile["coverage_metrics"]) != digest:
            raise ValueError("requester_report_source_coverage_mismatch")
        for key, metric in (("eligible_source_coverage_percent", "eligible_source_analysis"),
                            ("whole_repository_coverage_percent", "observed_supported_source_analysis")):
            if key in profile and (type(profile[key]) is bool or profile[key] != metrics[metric]["percentage"]):
                raise ValueError("requester_report_source_coverage_mismatch")
    # The cover can carry another copy of both populations. A conflicting or
    # unavailable inventory cannot substantiate numeric coverage on that cover.
    if len(profile_digests) > 1:
        raise ValueError("requester_report_conflicting_source_populations")
    # Use the headline's own rules for complete inventory and corroborated
    # percentages. Partial counts can remain in the appendix without implying
    # a measured population on the cover.
    from nico.comprehensive_score_assurance_ledger_v45 import source_security_assurance
    expected = canonical_sha256(source_security_assurance(canonical)["coverage_metrics"])
    for container in (canonical, assessment):
        assurance = container.get("source_security_assurance") or {}
        if "coverage_metrics" in assurance and canonical_sha256(assurance["coverage_metrics"]) != expected:
            raise ValueError("requester_report_source_coverage_mismatch")


DISPLAY_UNITS_ES = {
    'files': 'archivos', 'edges': 'relaciones', 'ratio': 'proporción',
    'groups': 'grupos', 'entries': 'entradas', 'functions': 'funciones',
    'levels': 'niveles', 'CC': 'CC', '/100': '/100',
}
DISPLAY_POPULATIONS = {
    'analyzed_source': ('Analyzed source', 'Código analizado'),
    'retained_preview': ('Retained preview', 'Vista previa conservada'),
    'source_inventory': ('Source inventory', 'Inventario de código'),
    'function_observations': ('Function observations', 'Observaciones de funciones'),
    'workflow_configuration': ('Workflow configuration', 'Configuración de flujos de trabajo'),
    'unavailable': ('Unavailable', 'No disponible'),
}


def _population_label(population, spanish):
    if population in DISPLAY_POPULATIONS:
        return DISPLAY_POPULATIONS[population][int(spanish)]
    # The projection has already allowlisted each status, language and method.
    _, language, method = population.split(':')
    names = {'python': 'Python', 'javascript-typescript': 'JavaScript / TypeScript'}
    methods = {
        'python_ast': ('Python syntax tree', 'Árbol sintáctico de Python'),
        'typescript_compiler_ast': ('TypeScript compiler syntax tree', 'Árbol sintáctico del compilador de TypeScript'),
    }
    return (('Funciones de ' if spanish else 'Functions in ') + names[language]
            + ' (' + methods[method][int(spanish)] + ')')


def report_tables(assessment, *, spanish=False, expected_identity=None):
    """Reuse the existing technical-analysis stage; no new report or score."""
    tables = []
    for section in assessment.get('sections') or []:
        if not isinstance(section, Mapping) or section.get('id') not in {'architecture_debt', 'velocity_complexity'}:
            continue
        projected = project_measurements(section.get('retained_measurements'), expected_identity)
        if not projected:
            continue
        architecture = section['id'] == 'architecture_debt'
        rows = []
        for record in projected['records']:
            unit = DISPLAY_UNITS_ES[record['unit']] if spanish else record['unit']
            display = (f"{record['value']} {unit}" if record['value'] is not None else 'No disponible' if spanish else 'Unavailable')
            states = {'scope_bound': ('scope-bound', 'vinculada al alcance'), 'measured': ('complete observed population', 'población observada completa'),
                      'partial': ('partial observed population', 'población observada parcial'), 'pending_review': ('pending review; not a confirmed defect', 'revisión pendiente; no es un defecto confirmado'),
                      'unavailable': ('unavailable', 'no disponible')}
            state = states[record['validation']][1 if spanish else 0]
            provenance_labels = {
                'complexity_evidence': ('Bound complexity collector', 'Recopilador de complejidad vinculado'),
                'complexity_evidence.profile_coverage': ('Bound source inventory', 'Inventario de código vinculado'),
                'source_function_measurements': ('Validated function observations', 'Observaciones de funciones validadas'),
                'assessment.sections.ci_cd': ('Exact-source CI configuration assessment', 'Evaluación de configuración de CI del código exacto'),
                'unavailable': ('Unavailable provenance', 'Procedencia no disponible'),
            }
            provenance = provenance_labels[record['provenance']][1 if spanish else 0]
            rows.append([record['label_es' if spanish else 'label_en'], display,
                         f"{_population_label(record['population'], spanish)}; {state}; {provenance}; SHA {record['commit_sha'] or '-'}"])

        missing = ('Required calibrated architecture-score input is missing or invalid; code measurements are not a calibrated architecture-quality score.' if architecture else
                   'Delivery performance is not measured: linked events, verified timestamps, observation window and sample size are not established. CI configuration and complexity are not delivery velocity.')
        if spanish:
            missing = ('Falta el dato válido requerido de puntuación calibrada de arquitectura; las mediciones de código no son una puntuación calibrada de calidad arquitectónica.' if architecture else
                       'El rendimiento de entrega no está medido: no se han establecido eventos vinculados, fechas verificadas, período ni tamaño de muestra. La configuración de CI y la complejidad no son velocidad de entrega.')
        if architecture and score_reason(section.get('score_input_provenance')).get('reason') == 'score_rubric_unverified':
            missing = ('No se ha verificado la rúbrica de puntuación de arquitectura para esta evaluación.' if spanish else
                       'The architecture scoring rubric has not been verified for this assessment.')
        elif architecture and section.get('score') is not None:
            missing = 'Retained measurements do not change the existing scoring contract.' if not spanish else 'Las mediciones conservadas no cambian el contrato de puntuación existente.'
        rows.append(['Limitaciones' if spanish else 'Limitations', missing, ''])
        tables.append({'measurement_contract': VERSION, 'title': ('Mediciones de arquitectura conservadas' if architecture else 'Configuración de CI y evidencia de entrega') if spanish else
                       ('Retained architecture measurements' if architecture else 'CI configuration and delivery evidence'),
                       'columns': ['Medida', 'Valor y unidad', 'Población, validación y procedencia'] if spanish else ['Measure', 'Value and unit', 'Population, validation and provenance'], 'rows': rows})
    return tables
