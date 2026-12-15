"""Display an authenticated NICO declaration without selecting or scoring a run."""
from __future__ import annotations

import re

from nico.ordinary_score_inputs import DECLARED_PYTHON as VERSION, DECLARED_VERSIONS as VERSIONS

TITLE = "NICO first-party review of declared Python import rules"
_LIMIT = ("Direct Python imports only. This review does not establish runtime behavior, "
          "overall architecture quality or independent certification.")
_LIMIT_V2 = ("NICO qualified v2 on one natural case and four controlled first-party cases. " + _LIMIT)
_CAPACITY = ("Delivery Capacity combines 60% rule conformance and 40% CI workflow evidence. "
             "This proxy does not measure delivery speed.")
_SCORE = "Declared rule conformance (%)"
_NO_SCORE = "No qualified score"
_SOURCE_WIDE = "Whole module"
_PROOF = "Declared evidence SHA-256"
_POLICY = "Declared policy version"
_MODULE = "Python module reviewed"
_FINDINGS = {
    ("forbid", "pass", "absent"): "Pass. No prohibited import found.",
    ("forbid", "violation", "present"): "Violation. Remove the prohibited import.",
    ("require", "pass", "present"): "Pass. Required import found.",
    ("require", "violation", "absent"): "Violation. Restore the missing import.",
}
_UNRESOLVED = {
    "ambiguous": "Unverified. Clarify the import origin.",
    "dynamic": "Unverified. Review dynamic loading.",
    "missing": "Unverified. Recover missing evidence.",
    "disagreement": "Unverified. Reconcile conflicting checks.",
    "stale": "Unverified. Refresh stale evidence.",
}
COPY_ES = {
    TITLE: "Evaluación de primera parte de NICO sobre reglas declaradas de importación de Python",
    _LIMIT: ("Solo importaciones directas de Python. No se evalúan la ejecución ni la calidad general "
             "de la arquitectura. Esta revisión no ofrece certificación independiente."),
    _CAPACITY: ("La capacidad de entrega combina el cumplimiento de reglas (60%) y la evidencia del flujo "
                "de integración continua (40%). Este indicador indirecto no mide la velocidad de entrega."),
    _POLICY: "Versión de la política declarada",
    _MODULE: "Módulo de Python evaluado",
    _PROOF: "SHA-256 de la evidencia declarada",
    _SCORE: "Cumplimiento de reglas declaradas (%)",
    _NO_SCORE: "Sin puntuación validada",
    _SOURCE_WIDE: "Módulo completo",
    "Declared review scope": "Alcance de la evaluación declarada",
    "Delivery Capacity interpretation": "Interpretación de la capacidad de entrega",
    "Applicable declared rules": "Reglas declaradas aplicables",
    "Verified declared rules": "Reglas declaradas verificadas",
    "Satisfied declared rules": "Reglas declaradas cumplidas",
    "Declared rule violations": "Infracciones de reglas declaradas",
    "Unverified declared rules": "Reglas declaradas sin verificar",
    "Non-applicable declared rules": "Reglas declaradas no aplicables",
    "Pass. No prohibited import found.": "Cumple. No se encontró la importación prohibida.",
    "Violation. Remove the prohibited import.": "Incumple. Elimine la importación prohibida.",
    "Pass. Required import found.": "Cumple. Se encontró la importación obligatoria.",
    "Violation. Restore the missing import.": "Incumple. Restablezca la importación faltante.",
    "Unverified. Clarify the import origin.": "Sin verificar. Aclare el origen de la importación.",
    "Unverified. Review dynamic loading.": "Sin verificar. Revise la carga dinámica.",
    "Unverified. Recover missing evidence.": "Sin verificar. Recupere la evidencia faltante.",
    "Unverified. Reconcile conflicting checks.": "Sin verificar. Concilie los resultados contradictorios.",
    "Unverified. Refresh stale evidence.": "Sin verificar. Actualice la evidencia obsoleta.",
}
COPY_ES[_LIMIT_V2] = "NICO validó la versión v2 con un caso natural y cuatro casos propios controlados. " + COPY_ES[_LIMIT]
for _number in range(1, 5):
    COPY_ES[f"Rule {_number} lines (first 5)"] = f"Líneas de la regla {_number} (primeras 5)"


def _require(condition):
    if not condition:
        raise ValueError("first_party_conformance_unverified")


def _scope():
    from scripts import ordinary_direct_policy_release_v1 as scope

    _, rules = scope._local_scan_scope()
    _require(len(rules) == 4)
    return scope._SOURCE, rules


def _location(lines):
    _require(type(lines) is list and all(type(n) is int and n > 0 for n in lines)
             and lines == sorted(set(lines)))
    return ", ".join(map(str, lines[:5])) or _SOURCE_WIDE


def projection(record):
    """Project only the fixed declaration and approved fields into the report."""
    source, fixed = _scope()
    digest = record["digest"]
    _require(record["version"] in VERSIONS and record["source"] == source
             and type(digest) is str and re.fullmatch("[a-f0-9]{64}", digest) and digest.strip("0"))
    details = []
    outcomes = []
    for index, (rule, fact) in enumerate(zip(fixed, record["rules"], strict=True), 1):
        obligation = rule["obligation"]
        _require(fact["rule"] == rule["rule"])
        outcome, reason = fact["outcome"], fact["reason"]
        if outcome == "unresolved":
            finding = _UNRESOLVED.get(reason)
        else:
            finding = _FINDINGS.get((obligation, outcome, reason))
        _require(finding is not None)
        label = ("Require " if obligation == "require" else "Prohibit ") + rule["base"]
        details.extend([[label, finding], [f"Rule {index} lines (first 5)", _location(fact["lines"])]])
        outcomes.append(outcome)
    passed = outcomes.count("pass")
    violations = outcomes.count("violation")
    unresolved = outcomes.count("unresolved")
    score = record["score"]
    _require(score is None or (type(score) is int and not unresolved and score == 25 * passed))
    return {
        "title": TITLE, "columns": ["Measure", "Value"],
        "literal_value_labels": [_POLICY, _MODULE, _PROOF],
        "rows": [
            [_POLICY, record["version"]], [_MODULE, source],
            ["Declared review scope", _LIMIT if record["version"] == VERSION else _LIMIT_V2],
            *details,
            ["Applicable declared rules", len(fixed)], ["Verified declared rules", passed + violations],
            ["Satisfied declared rules", passed], ["Declared rule violations", violations],
            ["Unverified declared rules", unresolved], ["Non-applicable declared rules", 0],
            [_SCORE, _NO_SCORE if score is None else score],
            ["Delivery Capacity interpretation", _CAPACITY], [_PROOF, digest],
        ],
    }


def retained_projection(table):
    """Reconstruct the sealed display only, without replaying a retired approval."""
    from scripts.ordinary_architecture_origins import _encode

    rows = table.get("rows")
    _require(type(rows) is list and len(rows) == 20
             and all(type(row) is list and len(row) == 2 for row in rows))
    source, fixed = _scope()
    states = {value: (state, reason) for (_, state, reason), value in _FINDINGS.items()}
    states.update({value: ("unresolved", reason) for reason, value in _UNRESOLVED.items()})
    rules = []
    for index, rule in enumerate(fixed):
        finding, location = rows[3 + index * 2][1], rows[4 + index * 2][1]
        _require(type(finding) is str and finding in states and type(location) is str)
        outcome, reason = states[finding]
        lines = [] if location == _SOURCE_WIDE else [int(n) for n in location.split(", ")]
        rules.append(dict(rule=rule["rule"], outcome=outcome, reason=reason, lines=lines))
    score = rows[-3][1]
    expected = projection(dict(version=rows[0][1], source=source, digest=rows[-1][1], rules=rules,
                               score=None if score == _NO_SCORE else score))
    _require(_encode(table) == _encode(expected))
    return expected
