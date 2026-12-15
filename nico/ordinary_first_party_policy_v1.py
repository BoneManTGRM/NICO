"""Optional NICO-only import disclosure. Never supplies a scoring input."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from typing import TYPE_CHECKING

from nico import declared_python_report_v1 as declared

if TYPE_CHECKING:
    from nico.exact_source_python_measurement_v1 import RunBinding
    from scripts.ordinary_direct_policy_signer_v1 import ExactPolicyApproval
    from scripts.ordinary_reviewer_sessions_v1 import Release


VERSION = "nico.first-party.local-scan.v1"
_STAGE = "architecture_and_data_flow"
_TITLE = "First-party Architecture Conformance"
_LIMIT = "Direct Python imports only. No Architecture grade or Delivery Capacity credit."
_POLICY = "Conformance policy version"
_SCOPE = "Module under review"
_PROOF = "Conformance evidence SHA-256"
_OUTCOMES = {
    "pass": "Rule satisfied", "violation": "Rule violated", "unknown": "Rule unresolved",
}
COPY_ES = {
    **declared.COPY_ES,
    _TITLE: "Conformidad de arquitectura evaluada por NICO",
    _LIMIT: "Solo importaciones directas de Python. Sin calificación de arquitectura ni puntos de capacidad de entrega.",
    _POLICY: "Versión de la política de conformidad",
    _SCOPE: "Módulo revisado",
    _PROOF: "SHA-256 de la evidencia de conformidad",
    "Conformance limits": "Límites de la evaluación de conformidad",
    "Lines with unresolved import origins": "Líneas con importaciones de origen sin resolver",
    "Applicable import rules": "Reglas de importación aplicables",
    "Verified import rules": "Reglas de importación verificadas",
    "Satisfied import rules": "Reglas de importación cumplidas",
    "Import violations": "Infracciones de importación",
    "Unresolved import rules": "Reglas de importación sin resolver",
    "Excluded import rules": "Reglas de importación excluidas",
    "Rule satisfied": "Se cumple la regla",
    "Rule violated": "Se infringe la regla",
    "Rule unresolved": "Sin evidencia concluyente",
    "Prohibit nico.cli": "Prohibir nico.cli",
    "Require nico.local_runtime_config": "Exigir nico.local_runtime_config",
    "Require nico.local_governance_service": "Exigir nico.local_governance_service",
    "Require nico.local_store": "Exigir nico.local_store",
}


@dataclass(frozen=True, slots=True, repr=False)
class Adoption:
    """Provisioned only by a reviewed release. No request or report input can set this."""

    run: RunBinding
    git_store: Path
    release: Release
    approval: ExactPolicyApproval
    matcher_sha256: str
    inventory_sha256: str
    receipt_sha256: str


# An existing reviewer declaration alone never enables report disclosure.
_ADOPTED: Adoption | None = None


def _require(condition):
    if not condition:
        raise ValueError("first_party_conformance_unverified")


def _table(rules, observations, digest):
    from scripts import ordinary_direct_policy_release_v1 as scope

    _, expected = scope._local_scan_scope()
    _require(len(rules) == len(expected) == len(observations) == 4)
    unresolved = {line for row in observations for line in row["unresolved_lines"]}
    outcomes = [row["outcome"] for row in observations]
    for rule, fixed in zip(rules, expected, strict=True):
        _require(all(rule[key] == value for key, value in fixed.items()))
    return _projection(expected, scope._SOURCE, outcomes, len(unresolved), digest)


def _projection(expected, source, outcomes, unresolved, digest):
    _require(type(unresolved) is int and unresolved >= 0 and type(digest) is str
             and re.fullmatch("[a-f0-9]{64}", digest) and digest.strip("0"))
    details = []
    for fixed, result in zip(expected, outcomes, strict=True):
        _require(result in _OUTCOMES)
        label = ("Require " if fixed["obligation"] == "require" else "Prohibit ") + fixed["base"]
        _require(label in COPY_ES)
        details.append([label, _OUTCOMES[result]])
    passed, violations, unknown = (outcomes.count(key) for key in ("pass", "violation", "unknown"))
    return {
        "title": _TITLE, "columns": ["Measure", "Value"],
        "literal_value_labels": [_POLICY, _SCOPE, _PROOF],
        "rows": [
            [_POLICY, VERSION], ["Conformance limits", _LIMIT], [_SCOPE, source],
            *details, ["Applicable import rules", len(expected)],
            ["Verified import rules", passed + violations], ["Satisfied import rules", passed],
            ["Import violations", violations], ["Unresolved import rules", unknown],
            ["Excluded import rules", 0], ["Lines with unresolved import origins", unresolved],
            [_PROOF, digest],
        ],
    }


def _declaration(selected):
    from nico import ordinary_direct_policy_v1 as policy
    from scripts import ordinary_direct_policy_release_v1 as scope
    from scripts import ordinary_direct_policy_signer_v1 as signer

    release, approval = selected.release, selected.approval
    signed = release.direct_policy
    _require(signer.verify_for_release(signed, approval=approval, release=release) == 4)
    _require(scope._scope(signed.document)["policy_version"] == "v1")
    pins = signer._release_separation(release, signed.authority, signed.verification_key)
    return policy.inventory(signed, pins, selected.run, approval.review_expires_at)


def _expected(context):
    selected = _ADOPTED
    if selected is None or context["run_id"] != selected.run.run_id:
        return None

    from dataclasses import asdict
    from nico import ordinary_direct_imports_v1 as direct
    from nico import ordinary_score_inputs as inputs
    from nico.exact_source_python_measurement_v1 import RunBinding
    from scripts import ordinary_architecture_origins as git
    from scripts import ordinary_direct_policy_release_v1 as scope

    stages = context["prior_stage_results"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    tree = snapshot["tree_sha"]
    run = selected.run
    _require(type(run) is RunBinding and run.repository == git._NICO and run.snapshot_tree_sha == tree)
    _require(all(value and context[key] == value for key, value in asdict(run).items()
                 if key != "snapshot_tree_sha"))
    _require(inputs._bound_stages(stages, context, run.evidence_ledger_id, scored=True))
    declaration, rules = _declaration(selected)
    matcher = sha256(Path(direct.__file__).read_bytes()).hexdigest()
    _require(matcher == selected.matcher_sha256)
    # The in-memory repository witness is confined to scoring. At report time
    # rejoin its persisted provenance, including abstentions, to the exact pin.
    assessment = stages["evidence_reconciliation_and_scoring"]["assessment"]
    inputs.validate_stage_projection(assessment, stages)
    _require(inputs.MARKER in assessment and snapshot["customer_id"] == run.customer_id
             and snapshot["project_id"] == run.project_id)
    proofs = [row["score_input_provenance"] for row in assessment["sections"]
              if row["id"] == "architecture_debt"]
    repo = stages["repository_and_delivery_evidence"]["repository_evidence"]
    receipt = repo["architecture_receipt"]
    _require(len(proofs) == 1 and proofs[0]["receipt_sha256"] == receipt["digest"] == selected.receipt_sha256
             and repo.get("evidence_id") and repo.get("commit_sha", run.commit_sha) == run.commit_sha
             and repo.get("evidence_ledger_id", run.evidence_ledger_id) == run.evidence_ledger_id)
    git._receipt(receipt, run.commit_sha, tree)
    _require(receipt["facts"]["imports"]["inventory_sha256"] == selected.inventory_sha256)
    evidence = direct.projection.evaluation_input(receipt, repo, context)
    _require(evidence is not None)
    store = selected.git_store
    inventory = git.read_inventory(store, run.commit_sha, tree)
    _require(inventory.get(scope._WITNESS) == ("100644", scope._WITNESS_BLOB))
    witness = dict(git.read_members(store, inventory, {scope._WITNESS}))[scope._WITNESS]
    _require(sha256(witness).hexdigest() == direct.boundary.POLICY_SHA256)
    git._protected_targets(evidence, *git._reproduce(store, inventory, receipt))
    sources = {scope._SOURCE} & evidence["source_modules"].keys()
    bodies = {p: raw for p, raw in git.read_members(store, inventory, sources)
              if len(raw) <= direct.MAX_SOURCE_BYTES}
    observations = direct.observe(rules, evidence, inventory, bodies)
    for row in observations:
        state = row["state"]
        if state == "verified_conformance" and (row["dynamic_lines"] or row["uncertain_lines"]):
            state = "unknown"
        # A confirmed forbidden import remains a violation despite other uncertainty.
        _require(state in {"verified_conformance", "verified_violation", "unknown"})
        row["outcome"] = {"verified_conformance": "pass", "verified_violation": "violation",
                          "unknown": "unknown"}[state]
    # Do not carry approval across expiry or withdrawal during Git replay.
    _require(_ADOPTED is selected and _declaration(selected) == (declaration, rules))
    digest = git._digest([VERSION, asdict(run), declaration, matcher, selected.inventory_sha256,
                          receipt["digest"], git._digest(evidence), observations])
    return _table(rules, observations, digest)


def _disclosure(context):
    from nico.declared_python_policy_v1 import report_record

    legacy = _expected(context)
    record = report_record(context)
    if record is None:
        return legacy
    _require(legacy is None)
    return declared.projection(record)


def _present(canonical):
    return [(stage["stage_id"], table) for stage in canonical.get("stage_summaries") or ()
            for table in stage.get("structured_tables") or () if isinstance(table, dict)
            and (table.get("title") in (_TITLE, COPY_ES[_TITLE], declared.TITLE, COPY_ES[declared.TITLE])
                 or any(isinstance(row, (list, tuple)) and (VERSION in row or any(v in row for v in declared.VERSIONS))
                        for row in table.get("rows") or ()))]


def attach(canonical, context):
    """Only the protected inputs can create this table, before canonical hashing."""
    _require(not _present(canonical))
    expected = _disclosure(context)
    if expected is not None:
        stages = [s for s in canonical["stage_summaries"] if s["stage_id"] == _STAGE]
        _require(len(stages) == 1)
        stages[0].setdefault("structured_tables", []).append(expected)


def require_readback(record, *editions):
    """Reconstruct the disclosure from the protected record, never a supplied table."""
    expected = _disclosure({**record["identity"], "prior_stage_results": record["stage_results"]})
    for canonical in editions:
        actual = _present(canonical)
        if expected is None:
            _require(not actual)
        else:
            from scripts.ordinary_architecture_origins import _encode

            _require(_encode(actual) == _encode([(_STAGE, expected)]))


def retained_rows(canonical):
    """Read a previously authenticated publication without selecting a policy again.

    Only the integrity-checked source record supplies this projection. Never
    use it in place of require_readback for a new issuance or activation.
    """
    present = _present(canonical)
    assessment = canonical.get("assessment") or {}
    records = [proof.get("declared_measurement")
               for section in assessment.get("sections") or () if isinstance(section, dict)
               and section.get("id") == "architecture_debt"
               and isinstance(proof := section.get("score_input_provenance"), dict)
               and proof.get("version") in declared.VERSIONS]
    if records and records != [None]:
        from nico.ordinary_score_inputs import valid_score_population

        _require(len(records) == 1 and valid_score_population(assessment)
                 and len(present) == 1 and present[0][1].get("title") == declared.TITLE)
    if not present:
        return None
    from scripts import ordinary_direct_policy_release_v1 as scope
    from scripts.ordinary_architecture_origins import _encode

    _require(len(present) == 1 and present[0][0] == _STAGE)
    table = present[0][1]
    if table.get("title") == declared.TITLE:
        expected = declared.retained_projection(table)
        _require(len(records) == 1 and records[0] is not None
                 and _encode(expected) == _encode(declared.projection(records[0])))
        return tuple(tuple(row) for row in expected["rows"])
    rows = table.get("rows")
    _require(type(rows) is list and len(rows) == 15
             and all(type(row) is list and len(row) == 2 for row in rows))
    _, fixed = scope._local_scan_scope()
    states = {label: state for state, label in _OUTCOMES.items()}
    outcomes = [states.get(value) for _, value in rows[3:7]]
    expected = _projection(fixed, scope._SOURCE, outcomes, rows[-2][1], rows[-1][1])
    _require(_encode(table) == _encode(expected))
    return tuple(tuple(row) for row in expected["rows"])


def verify_printed(content, canonical, locale):
    """Check newly rendered bytes against the already validated canonical table."""
    rows = retained_rows(canonical)
    if rows is None:
        return
    from io import BytesIO
    from pypdf import PdfReader

    verify_retained(PdfReader(BytesIO(content), strict=True), rows, locale)


def verify_retained(reader, rows, locale):
    """Use the same sealed PDF reader as certificate and score verification."""
    _require(locale in ("en", "es-MX"))
    copy = COPY_ES if locale == "es-MX" else {}

    def compact(value):
        return "".join(str(value).split())

    # A wrapped cell may span several text lines. Keep the boundaries so a
    # prefix of a longer value cannot satisfy a count, outcome or digest.
    fragments = []
    boundaries = {0}
    length = 0
    for page in reader.pages:
        for line in page.extract_text().splitlines():
            fragment = compact(line)
            fragments.append(fragment)
            length += len(fragment)
            boundaries.add(length)
    text = "".join(fragments)
    _require(rows and rows[0][1] in (VERSION, *declared.VERSIONS))
    title = declared.TITLE if rows[0][1] in declared.VERSIONS else _TITLE
    heading = compact(copy.get(title, title))
    _require(text.count(heading) == 1 and text.count(rows[0][1]) == 1
             and text.count(VERSION) + sum(text.count(v) for v in declared.VERSIONS) == 1
             and sum(text.count(compact(name)) for name in
                     (_TITLE, COPY_ES[_TITLE], declared.TITLE, COPY_ES[declared.TITLE])) == 1)
    start = text.index(heading) + len(heading)
    for label, value in rows:
        key = compact(copy.get(label, label))
        pair = key + compact(copy.get(value, value))
        _require(text.count(key, start) == 1)
        pos = text.find(pair, start)
        _require(pos in boundaries and pos + len(key) in boundaries and pos + len(pair) in boundaries)
        start = pos + len(pair)
