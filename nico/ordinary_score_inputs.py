"""Ordinary score inputs. Only server-witnessed receipts can supply measurements."""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import re

from nico.ordinary_architecture_approval import matching_approval, projection_approval
from nico.ordinary_architecture_receipt import SUPPLEMENTED, VERSION as ARCHITECTURE_RECEIPT

ARCHITECTURE = "nico.architecture-score-input.v2"
DECLARED_PYTHON = "nico.declared-python.v1"
DECLARED_V2 = "nico.declared-python.v2"
DECLARED_VERSIONS = (DECLARED_PYTHON, DECLARED_V2)
LEGACY_DELIVERY = "nico.delivery-score-input.v2"
DELIVERY = "nico.delivery-score-input.v3"
MARKER = "ordinary_score_inputs"
_CONTROLS = {"code_audit", "dependency_health", "secrets_review", "static_analysis",
             "ci_cd", "architecture_debt", "velocity_complexity"}
REASONS = {
    "declared_rules_unresolved": (
        "The two checks could not verify every applicable Python import rule. No conformance score is available.",
        "Las dos verificaciones no pudieron confirmar todas las reglas aplicables de importación de Python. No hay puntuación de cumplimiento."),
    "declared_scope_unverified": (
        "NICO could not verify the declared Python scope, release decision or evidence for this run.",
        "NICO no pudo verificar el alcance declarado de Python, la autorización o la evidencia de esta ejecución."),
    "architecture_receipt_untrusted": (
        "Architecture lacks a protected source receipt matching this run and revision.",
        "Falta un comprobante protegido de código fuente que corresponda a esta ejecución y revisión de Arquitectura."),
    "architecture_inventory_unavailable": (
        "Architecture could not verify the complete source inventory.",
        "No se pudo verificar el inventario completo de código fuente para Arquitectura."),
    "architecture_scope_empty": (
        "Architecture found no eligible source modules.",
        "Arquitectura no encontró módulos de código fuente elegibles."),
    "architecture_scope_incomplete": (
        "Architecture lacks verified observations for some eligible files.",
        "Faltan observaciones verificadas de algunos archivos elegibles para Arquitectura."),
    "architecture_calibration_missing": (
        "Architecture has no approved scoring rubric with independent calibration.",
        "Arquitectura no cuenta con una rúbrica de puntuación aprobada con calibración independiente."),
    "architecture_rubric_inapplicable": (
        "The approved Architecture rubric cannot grade these source observations.",
        "La rúbrica aprobada de Arquitectura no permite calificar estas observaciones del código fuente."),
    "architecture_score_missing": (
        "Delivery Capacity requires an accepted Architecture score for this revision.",
        "Para calificar la capacidad de entrega se requiere una puntuación aceptada de Arquitectura para esta revisión."),
    "workflow_receipt_untrusted": (
        "Delivery Capacity lacks a protected CI receipt matching this run and revision.",
        "Falta un comprobante protegido de CI que corresponda a esta ejecución y revisión para Capacidad de entrega."),
    "workflow_inventory_unavailable": (
        "Delivery Capacity could not verify the CI workflow inventory.",
        "No se pudo verificar el inventario de flujos de CI para Capacidad de entrega."),
    "workflow_inventory_empty": (
        "The verified tree contains no direct CI workflow files for Delivery Capacity.",
        "La revisión verificada no contiene flujos de CI directamente en .github/workflows para evaluar la capacidad de entrega."),
    "workflow_inventory_incomplete": (
        "Delivery Capacity lacks verified configuration for the complete CI workflow inventory.",
        "Falta verificar la configuración de todos los flujos de CI para evaluar la capacidad de entrega."),
}


def reason_text(code: str, *, spanish: bool = False) -> str:
    return REASONS[code][int(spanish)]


def _hash(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value) and value.strip("0"))


def _score(value: object) -> bool:
    return type(value) is int and 0 <= value <= 100


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def marked(repo: dict) -> bool:
    return any(key in repo for key in ("architecture_receipt", "architecture_approval", "workflow_receipt"))


def _bound_stages(stages: Mapping, identity: Mapping, ledger: str, *, scored: bool) -> bool:
    """Join the protected envelopes as well as the receipts inside them."""
    names = ["immutable_repository_snapshot", "repository_and_delivery_evidence"]
    if scored:
        names.append("evidence_reconciliation_and_scoring")
    for name in names:
        stage = stages.get(name)
        if (not isinstance(stage, Mapping) or stage.get("stage_id") != name or stage.get("status") != "complete"
                or stage.get("evidence_ledger_id") != ledger
                or any(stage.get(k) != identity[k] for k in ("run_id", "repository", "commit_sha"))):
            return False
    return True


def _receipt(context: dict, repo: dict, key: str) -> dict | None:
    from nico import ordinary_architecture_receipt, ordinary_workflow_receipt
    from nico.source_function_witness_v1 import witnessed_repository

    try:
        if not witnessed_repository(context, repo):
            return None
        snapshot = context["prior_stage_results"]["immutable_repository_snapshot"]["snapshot"]
        identity = {k: snapshot[k] for k in ("run_id", "repository", "customer_id", "project_id",
                                              "commit_sha", "snapshot_id", "tree_sha")}
        if (snapshot["status"] != "attached" or repo["status"] != "attached"
                or not repo.get("evidence_id")
                or any(k in repo and repo[k] != context[k] for k in ("commit_sha", "evidence_ledger_id"))
                or repo["idempotent_reuse"] is not False
                or any(context[k] != identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "commit_sha"))
                or any(repo[k] != identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "snapshot_id"))
                or repo["snapshot_commit_sha"] != identity["commit_sha"]
                or repo["snapshot_tree_sha"] != identity["tree_sha"]):
            return None
        value = repo[key]
        if key == "architecture_receipt":
            if not ordinary_architecture_receipt.valid_receipt(value, identity):
                return None
            if value["facts"] and value["facts"]["observation_sha256"] != repo["architecture_evidence"]["source_observation"]["observation_sha256"]:
                return None
        elif (not ordinary_workflow_receipt.valid_receipt(value, identity)
              or value["version"] != ordinary_workflow_receipt.VERSION
              or (value["status"] == "verified"
                  and not _matches_workflow_inventory(repo, value, context["prior_stage_results"]))):
            return None
        return value
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def _provenance(version, receipt, score, reasons):
    return {
        "version": version, "accepted_score": score, "fallback_used": False,
        "status": "scored" if score is not None else "not_scored",
        "reason": reasons[0] if reasons else "scored", "reasons": reasons,
        "receipt_sha256": receipt["digest"] if receipt else None,
        "receipt_status": receipt["status"] if receipt else "untrusted",
        "scope": {k: receipt[k] for k in ("eligible", "observed", "missing", "unsupported")} if receipt else {},
    }


def _verified_origin(evidence: dict | None) -> bool:
    """Keep private import-clearance diagnostics outside the score record."""
    from nico.ordinary_architecture_decision import origin_status

    return evidence is not None and origin_status(evidence) == "verified"


def architecture_input(context: dict, repo: dict) -> tuple[int | None, dict]:
    from nico.ordinary_architecture_receipt import evaluation_input
    from nico.source_function_witness_v1 import record_architecture_decision

    from nico import declared_python_policy_v1 as declared

    receipt = _receipt(context, repo, "architecture_receipt")
    first_party = declared.scoring_input(context, repo, receipt)
    if first_party is not None:
        record_architecture_decision(first_party)
        return first_party["accepted_score"], first_party
    application = repo.get("architecture_approval")
    rubric = None
    if (receipt and application and _bound_stages(context["prior_stage_results"], receipt["identity"],
                                                  context["evidence_ledger_id"], scored=False)):
        rubric = matching_approval(receipt, context["evidence_ledger_id"], application, scoring=True)
    evidence = evaluation_input(receipt, repo, context) if rubric is not None else None
    if rubric is not None and evidence is None:
        # The presented source rows do not reproduce the protected input.
        receipt = rubric = None
    reasons = []
    score = None
    if receipt is None:
        reasons.append("architecture_receipt_untrusted")
    elif receipt["status"] == "unavailable":
        reasons.append("architecture_inventory_unavailable")
    elif receipt["status"] == "incomplete":
        reasons.append("architecture_scope_incomplete")
    elif not receipt["facts"]["components"]:
        reasons.append("architecture_scope_empty")
    if rubric is None:
        reasons.append("architecture_calibration_missing")
    elif not reasons:
        # The evaluator is pinned in the release, never selected by the receipt.
        try:
            candidate = rubric.evaluate(evidence) if _verified_origin(evidence) else None
        except Exception:
            # A policy error cannot grant a grade or remove the other controls.
            candidate = None
        # Evaluation may span expiry or release retirement. Never attest a
        # result against a different application or an expired decision.
        current = matching_approval(receipt, context["evidence_ledger_id"], application, scoring=True)
        if current != rubric:
            rubric = None
            reasons.append("architecture_calibration_missing")
        elif _score(candidate):
            score = candidate
        else:
            reasons.append("architecture_rubric_inapplicable")
    result = _provenance(ARCHITECTURE, receipt, score, reasons)
    if rubric is not None:
        result.update(**rubric.pins, application_sha256=_digest(application))
    record_architecture_decision(result)
    return score, result


def capacity_score(architecture: int | None, ci: int | None) -> int | None:
    if not _score(architecture) or not _score(ci):
        return None
    return round(architecture * 0.60 + ci * 0.40)


def _accepted_architecture(context: dict, repo: dict, section: dict) -> int | None:
    from nico.ordinary_architecture_receipt import evaluation_input
    from nico.source_function_witness_v1 import record_architecture_decision, witnessed_architecture_decision

    try:
        proof = section["score_input_provenance"]
        value = proof["accepted_score"]
        if (not _score(value) or section["id"] != "architecture_debt"
                or section.get("exclude_from_maturity", False) is not False
                or section.get("directly_scored", True) is not True or section.get("supplemental", False) is not False
                or proof["version"] not in (ARCHITECTURE, *DECLARED_VERSIONS) or proof["status"] != "scored"
                or not witnessed_architecture_decision(proof)
                or any(type(section.get(k)) is not int or section[k] != value
                       for k in ("presented_score", "score", "source_score"))
                or any(k in section and (type(section[k]) is not int or section[k] != value)
                       for k in ("score_value", "technical_score"))):
            return None
        receipt = _receipt(context, repo, "architecture_receipt")
        if proof["version"] in DECLARED_VERSIONS:
            from nico import declared_python_policy_v1 as declared

            if declared.current_input(context, repo, receipt, proof):
                return value
            record_architecture_decision(declared._proof(receipt, None, proof["version"]))
            return None
        if (receipt is None or receipt["status"] != "verified" or proof["receipt_sha256"] != receipt["digest"]
                or proof["application_sha256"] != _digest(repo["architecture_approval"])
                or not _bound_stages(context["prior_stage_results"], receipt["identity"],
                                     context["evidence_ledger_id"], scored=False)
                or not _verified_origin(evaluation_input(receipt, repo, context))):
            return None
        if matching_approval(receipt, context["evidence_ledger_id"], repo["architecture_approval"], scoring=True) is None:
            # Retire this call's provisional result. Do not evaluate again
            # or treat an inconsistent section as an expired approval.
            record_architecture_decision(_provenance(ARCHITECTURE, receipt, None, ["architecture_calibration_missing"]))
            return None
        return value
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
        return None


def withdrawn_architecture_input(context: dict, repo: dict) -> dict | None:
    """Return only the same-call witnessed withdrawal, never a retained grade."""
    from nico.source_function_witness_v1 import witnessed_architecture_decision

    receipt = _receipt(context, repo, "architecture_receipt")
    if receipt is None or receipt["status"] != "verified":
        return None
    from nico import declared_python_policy_v1 as declared

    for version in DECLARED_VERSIONS:
        withdrawn = declared._proof(receipt, None, version)
        if witnessed_architecture_decision(withdrawn):
            return withdrawn
    proof = _provenance(ARCHITECTURE, receipt, None, ["architecture_calibration_missing"])
    return proof if witnessed_architecture_decision(proof) else None


def witnessed_workflows(context: dict, repo: dict) -> dict | None:
    return _receipt(context, repo, "workflow_receipt")


def _ci_inputs(receipt: Mapping, version: str) -> dict:
    return {"version": version, "configuration_controls": dict(receipt["configuration_controls"]),
            "explicit_permissions_present": receipt["explicit_permissions_present"]}


def workflow_objectives(observed: int, commit: str, inputs: Mapping) -> dict:
    """Use the same objective fields for the active provider and retained replay."""
    return {"workflow_file_count": observed, "workflow_configuration_snapshot_sha": commit,
            "configuration_controls": dict(inputs["configuration_controls"]),
            "explicit_permissions_present": inputs["explicit_permissions_present"]}


def _replay_ci(proof: Mapping, inputs: Mapping | None, commit: str, *,
               current: bool = False) -> tuple[int | None, dict | None]:
    """Rebuild only the measured CI configuration under its exact retained rubric."""
    from nico.ordinary_workflow_receipt import valid_controls

    if (proof["receipt_status"] != "verified" or not _valid_scope(proof, workflow=True)
            or not isinstance(inputs, Mapping)
            or set(inputs) != {"version", "configuration_controls", "explicit_permissions_present"}
            or not valid_controls(inputs["configuration_controls"])
            or type(inputs["explicit_permissions_present"]) is not bool
            or not isinstance(commit, str) or not re.fullmatch("[0-9a-f]{40}", commit) or not commit.strip("0")):
        return None, None

    # Select a known implementation by retained contract, independent of
    # whichever provider happens to be installed when rendering the report.
    if inputs["version"] == "nico.immutable-ci-score.v1":
        from nico.comprehensive_native_providers_v3 import _native_immutable_ci_score as replay
    elif inputs["version"] == "nico.provider-control-objective-parity.v1":
        from nico.provider_control_objective_parity_v1 import provider_neutral_immutable_ci_score as replay
    else:
        return None, None
    if current:
        # A submitted section cannot select a different historical formula
        # from the provider that owns this scoring call.
        from nico.comprehensive_native_providers_v3 import _immutable_ci_score
        if replay is not _immutable_ci_score:
            return None, None
    ci, _, _, expected = replay(workflow_objectives(proof["scope"]["observed"], commit, inputs), commit)
    return ci, expected


def _matches_ci_section(section: Mapping, ci: int | None, expected: Mapping) -> bool:
    # Compare typed objective values, revision, rubric and coverage. Mutable
    # run/job history is disclosure only and never enters this calculation.
    def immutable(contract: Mapping) -> str:
        return _digest({k: v for k, v in contract.items() if k != "operational_trend"})

    return (section.get("id") == "ci_cd"
            and immutable(section["score_contract"]) == immutable(expected)
            and section.get("exclude_from_maturity", False) is (ci is None)
            and all(type(section.get(key)) is type(ci) and section.get(key) == ci
                    for key in ("presented_score", "score", "source_score"))
            and all(key not in section or (type(section[key]) is type(ci) and section[key] == ci)
                    for key in ("score_value", "technical_score", "configuration_maturity_score")))


def _verified_ci_score(proof: Mapping, section: Mapping, commit: str, *, current: bool = False) -> int | None:
    """Require the same immutable objectives at scoring and readback."""
    ci, expected = _replay_ci(proof, proof["ci_inputs"], commit, current=current)
    if not _score(ci) or expected is None or not _matches_ci_section(section, ci, expected):
        return None
    return ci


def _matches_workflow_inventory(repo: Mapping, receipt: Mapping, stages: Mapping) -> bool:
    """Join readable direct paths to the retained tree, including receipt-only reads."""
    from itertools import islice

    from nico.ordinary_workflow_receipt import MAX_WORKFLOW_FILES, valid_controls, workflow_path

    workflow = repo.get("workflow_evidence")
    if not isinstance(workflow, Mapping):
        return False
    count, paths = workflow.get("workflow_file_count"), workflow.get("workflow_files")
    # Readable but unsupported YAML can establish presence. Missing files cannot.
    if (type(count) is not int or not isinstance(paths, list)
            or not 0 <= count <= min(MAX_WORKFLOW_FILES, receipt["observed"] + receipt["unsupported"])
            or (receipt["inventory_complete"] and count < receipt["observed"])
            or count != len(paths) or not all(workflow_path(path) for path in paths) or paths != sorted(set(paths))):
        return False
    # Another in-tree path can have the same count. Compare the original
    # readable set if the technical stage retained it, without binding history.
    technical = stages.get("ci_cd_architecture_complexity_velocity")
    analysis = technical.get("technical_analysis") if isinstance(technical, Mapping) else None
    summaries = [workflow]
    if isinstance(analysis, Mapping) and "workflow" in analysis:
        retained = analysis["workflow"]
        if (not isinstance(retained, Mapping) or retained.get("workflow_files") != paths
                or type(retained.get("workflow_file_count")) is not int or retained["workflow_file_count"] != count):
            return False
        summaries.append(retained)
    identity = receipt["identity"]
    if receipt["status"] == "verified":
        # Capture stamps these fields from the parsed receipt. Provider
        # coverage flags and mutable operational outcomes are not inputs.
        for summary in summaries:
            controls = summary.get("configuration_controls")
            if (summary.get("workflow_configuration_snapshot_sha") != identity["commit_sha"]
                    or not valid_controls(controls) or controls != receipt["configuration_controls"]
                    or summary.get("explicit_permissions_present") is not receipt["explicit_permissions_present"]):
                return False
    if count:
        # The workflow reader may fetch outside the primary source sample.
        # Rejoin its bounded direct paths to the retained Git inventory.
        manifest = repo.get("execution_input_manifest")
        if (not isinstance(manifest, Mapping) or manifest.get("schema") != "nico.snapshot-execution-inputs.v1"
                or manifest.get("snapshot_commit_sha") != identity["commit_sha"]
                or manifest.get("snapshot_tree_sha") != identity["tree_sha"]
                or manifest.get("snapshot_identity_verified") is not True
                or not isinstance(manifest.get("inventory_paths"), list)
                or not all(isinstance(p, str) and p and "\x00" not in p for p in manifest["inventory_paths"])
                or not isinstance(manifest.get("excluded_paths"), list)
                or not all(isinstance(path, str) for path in manifest["excluded_paths"])
                or manifest.get("manifest_sha256") != _digest({
                    k: v for k, v in manifest.items() if k != "manifest_sha256"
                })):
            return False
        # A subset can establish presence, never a complete configuration.
        # Look one past the cap so a longer inventory cannot pass by truncation.
        direct = list(islice(filter(workflow_path, manifest["inventory_paths"]), MAX_WORKFLOW_FILES + 1))
        if receipt["status"] == "verified" and (manifest.get("inventory_complete") is not True or paths != direct):
            return False
        if not set(paths) <= set(direct[:MAX_WORKFLOW_FILES]).difference(manifest["excluded_paths"]):
            return False
    return True


def _matches_partial_ci(repo: Mapping, section: Mapping, receipt: Mapping, stages: Mapping) -> bool:
    """Replay file presence only. A partial inventory proves no configuration objectives."""
    from nico.provider_control_objective_parity_v1 import provider_neutral_immutable_ci_score

    if not _matches_workflow_inventory(repo, receipt, stages):
        return False
    workflow = repo["workflow_evidence"]
    count = workflow["workflow_file_count"]
    if (not isinstance(section.get("score_contract"), Mapping)
            or workflow.get("configuration_controls") != receipt["configuration_controls"]
            or workflow.get("explicit_permissions_present") is not receipt["explicit_permissions_present"]
            or workflow.get("workflow_configuration_snapshot_sha") is not None
            or workflow.get("workflow_configuration_assessed", True) is not (count > 0)):
        return False

    # Replay the provider's assessment flags too. Dropping these flags can
    # hide an extra assessed objective behind an unchanged rounded score.
    inputs = {key: workflow[key] for key in (
        "workflow_file_count", "workflow_configuration_assessed", "permission_control_assessed",
        "permission_control_state", "configuration_control_states",
    ) if key in workflow}
    ci, _, _, expected = provider_neutral_immutable_ci_score(inputs, receipt["identity"]["commit_sha"])
    return expected["evaluated_control_count"] == int(count > 0) and _matches_ci_section(section, ci, expected)


def delivery_input(context: dict, repo: dict, architecture: dict, ci_section: dict) -> dict:
    receipt = witnessed_workflows(context, repo)
    reasons = []
    ci = retained = None
    if receipt is None:
        reasons.append("workflow_receipt_untrusted")
    elif receipt["status"] != "verified":
        reasons.append("workflow_inventory_" + receipt["status"])
    else:
        contract = ci_section.get("score_contract") if isinstance(ci_section, Mapping) else None
        if isinstance(contract, Mapping):
            retained = _ci_inputs(receipt, contract.get("version"))
            proof = {**_provenance(DELIVERY, receipt, None, reasons), "ci_inputs": retained}
            ci = _verified_ci_score(proof, ci_section, context["commit_sha"], current=True)
        if ci is None:
            retained = None
            reasons.append("workflow_receipt_untrusted")
    extra = {}
    source = architecture.get("score_input_provenance") if isinstance(architecture, Mapping) else None
    if isinstance(source, Mapping) and source.get("version") in DECLARED_VERSIONS:
        from nico import declared_python_policy_v1 as declared

        extra["architecture_policy"] = source["version"]
        if ci is not None and not declared.workflow_matches(receipt, source["version"]):
            ci = retained = None
            reasons.append("workflow_receipt_untrusted")
    # Workflow inventory and objective replay can span a grant deadline.
    # Rejoin the witnessed Architecture decision immediately before combining.
    architecture_score = _accepted_architecture(context, repo, architecture)
    if architecture_score is None:
        reasons.insert(0, "architecture_score_missing")
    score = capacity_score(architecture_score, ci)
    return {**_provenance(DELIVERY, receipt, score, reasons), "ci_score": ci, "architecture_score": architecture_score,
            "ci_inputs": retained, "delivery_performance_measured": False, **extra}


def population_marker(assessment: Mapping, snapshot: Mapping) -> dict:
    # A projection check, never a substitute for the server-side witness.
    proofs = {s["id"]: s["score_input_provenance"] for s in assessment["sections"]
              if s["id"] in ("architecture_debt", "velocity_complexity")}
    identity = {k: assessment[k] for k in ("run_id", "repository", "commit_sha")}
    identity.update(snapshot_id=snapshot.get("snapshot_id"), tree_sha=snapshot.get("tree_sha"))
    return {"version": "nico.ordinary-score-inputs.v1", **identity, "inputs_sha256": _digest([identity, proofs])}


def _valid_scope(proof: Mapping, *, workflow: bool) -> bool:
    from nico.ordinary_workflow_receipt import MAX_WORKFLOW_FILES

    scope, status = proof["scope"], proof["receipt_status"]
    if status == "untrusted":
        return scope == {} and proof["receipt_sha256"] is None
    if (not _hash(proof["receipt_sha256"]) or not isinstance(scope, Mapping)
            or set(scope) != {"eligible", "observed", "missing", "unsupported"}
            or any(type(count) is not int or count < 0 for count in scope.values())):
        return False
    # Unsupported workflow entries belong to the direct-file inventory.
    # Unsupported languages are outside the static observer's eligible scope.
    eligible = scope["eligible"]
    if ((workflow and scope["observed"] > MAX_WORKFLOW_FILES)
            or eligible != scope["observed"] + scope["missing"] + (scope["unsupported"] if workflow else 0)):
        return False
    if status in ("empty", "unavailable"):
        return eligible == 0
    if status == "verified":
        return eligible > 0 and scope["observed"] == eligible
    return status == "incomplete" and eligible > 0 and (workflow or scope["missing"] > 0)


def valid_score_population(assessment: Mapping) -> bool:
    """Validate the two dependent rows together, preserving pre-receipt reports."""
    try:
        rows = [s for s in (assessment.get("sections") or []) if isinstance(s, Mapping)]
        if MARKER not in assessment:
            return not any(isinstance(s.get("score_input_provenance"), Mapping)
                           and s["score_input_provenance"].get("version") in (ARCHITECTURE, *DECLARED_VERSIONS, DELIVERY, LEGACY_DELIVERY)
                           for s in rows)
        marker = assessment[MARKER]
        if (len(assessment["sections"]) != len(_CONTROLS) or len(rows) != len(_CONTROLS) or {s["id"] for s in rows} != _CONTROLS
                or marker != population_marker(assessment, marker)):
            return False
        sections = {s["id"]: s for s in rows}
        capacity = sections["velocity_complexity"]
        delivery = capacity["score_input_provenance"]
        if delivery["version"] not in (DELIVERY, LEGACY_DELIVERY):
            return False
        arch = sections["architecture_debt"]["score_input_provenance"]
        first_party = arch["version"] in DECLARED_VERSIONS
        if first_party:
            from nico import declared_python_policy_v1 as declared

            if (delivery["version"] != DELIVERY or delivery.get("architecture_policy") != arch["version"]
                    or not declared.valid_record(arch, marker)):
                return False
        elif "architecture_policy" in delivery or "declared_measurement" in arch:
            return False
        version_arch = arch["version"] if first_party else ARCHITECTURE
        for control, version in (("architecture_debt", version_arch), ("velocity_complexity", delivery["version"])):
            row = sections[control]
            proof = row["score_input_provenance"]
            value, reasons = proof["accepted_score"], proof["reasons"]
            if (proof["version"] != version or proof["fallback_used"] is not False
                    or not isinstance(reasons, list) or any(r not in REASONS for r in reasons)
                    or proof["reason"] != (reasons[0] if reasons else "scored")
                    or any(row.get(k, value) != value or type(row.get(k, value)) is not type(value)
                           for k in ("presented_score", "score", "source_score", "score_value", "technical_score"))
                    or "presented_score" not in row):
                return False
            status = proof["receipt_status"]
            if not _valid_scope(proof, workflow=control == "velocity_complexity"):
                return False
            if value is None:
                if not reasons or proof["status"] != "not_scored" or row.get("exclude_from_maturity") is not True:
                    return False
            elif (not _score(value) or reasons or proof["status"] != "scored" or row.get("exclude_from_maturity") is True
                  or status != "verified"):
                return False
        a, ci = arch["accepted_score"], delivery["ci_score"]
        applied = "application_sha256" in arch
        if applied:
            rubric = projection_approval(arch["approval_sha256"])
            if (rubric is None or arch["receipt_status"] != "verified" or not _hash(arch["application_sha256"])
                    or (rubric.receipt_version in (SUPPLEMENTED, ARCHITECTURE_RECEIPT)) != (delivery["version"] == DELIVERY)
                    or any(arch[key] != pin for key, pin in rubric.pins.items())):
                return False
        elif (not first_party and a is not None) or any(key in arch for key in ("rubric_version", "rubric_sha256", "evaluator_sha256",
                                                          "approval_sha256", "independent_calibration_sha256",
                                                          "holdout_result_sha256")):
            return False
        if ci is not None and (not _score(ci) or delivery["receipt_status"] != "verified"):
            return False
        if delivery["version"] == LEGACY_DELIVERY:
            # The v2 row stored the receipt digest only. Rejoin its CI
            # measurements in validate_stage_projection before rendering.
            expected_score = capacity_score(a, ci)
            if "ci_inputs" in delivery:
                return False
        else:
            ci_row = sections["ci_cd"]
            ci_contract = ci_row.get("score_contract") or {}
            # When capacity has no CI input, replay returns early. A provider
            # with no evaluated objectives still cannot support a standalone
            # number. A measured zero has evaluated objectives and remains valid.
            if ci_contract.get("version") == "nico.provider-control-objective-parity.v1":
                evaluated = ci_contract["evaluated_control_count"]
                values = ci_contract["score_inputs"]
                if (type(evaluated) is not int or evaluated < 0
                        or any(v is not None and type(v) is not bool for v in values.values())
                        or ci_contract["objective_states"] != {
                            k: "not_assessed" if v is None else "passed" if v else "failed"
                            for k, v in values.items()
                        }
                        or evaluated != sum(v is not None for v in values.values())):
                    return False
                aliases = ("presented_score", "score", "source_score", "score_value",
                           "technical_score", "configuration_maturity_score")
                if evaluated == 0 and (ci_row.get("exclude_from_maturity") is not True
                                       or any(ci_row.get(key) is not None for key in aliases)):
                    return False
            expected_ci = _verified_ci_score(delivery, ci_row, assessment["commit_sha"])
            expected_score = capacity_score(a, expected_ci)
            contract = capacity["score_contract"]
            if (contract["version"] != "nico.immutable-delivery-capacity.v1"
                    or contract["architecture_weight"] != 0.60 or contract["immutable_ci_weight"] != 0.40
                    or contract["mutable_activity_affects_technical_score"] is not False
                    or delivery["delivery_performance_measured"] is not False
                    or (delivery["ci_inputs"] is None) != (ci is None)
                    or ci != expected_ci):
                return False
        missing = {
            "untrusted": "architecture_receipt_untrusted", "empty": "architecture_scope_empty",
            "unavailable": "architecture_inventory_unavailable", "incomplete": "architecture_scope_incomplete",
        }.get(arch["receipt_status"])
        expected_arch = [missing] if missing else []
        if not applied and not missing and arch["reason"] == "architecture_scope_empty":
            expected_arch.append("architecture_scope_empty")  # Only manifests were observed.
        # A later release must not retroactively change an unscored run.
        if not applied:
            expected_arch.append("architecture_calibration_missing")
        elif not expected_arch and a is None:
            expected_arch.append("architecture_rubric_inapplicable")
        if not first_party and arch["reasons"] != expected_arch:
            return False
        expected_reasons = [] if a is not None else ["architecture_score_missing"]
        if ci is None:
            status = delivery["receipt_status"]
            expected_reasons.append("workflow_receipt_untrusted" if status in ("untrusted", "verified")
                                    else "workflow_inventory_" + status)
        return (type(delivery["architecture_score"]) is type(a) and delivery["architecture_score"] == a
                and delivery["accepted_score"] == expected_score
                and delivery["reasons"] == expected_reasons)
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
        return False


def validate_stage_projection(assessment: Mapping, stages: Mapping) -> None:
    """Join the original scoring row to its protected source stage before rendering.

    This is a consistency check within the authorized report path. It grants
    neither permission to render nor numeric credit to a retained document.
    """
    from nico import ordinary_architecture_receipt, ordinary_workflow_receipt

    source = stages.get("repository_and_delivery_evidence")
    repo = source.get("repository_evidence") if isinstance(source, Mapping) else None
    if not isinstance(repo, Mapping):
        repo = {}
    if MARKER not in assessment:
        if marked(repo) or not valid_score_population(assessment):
            raise ValueError("ordinary_score_inputs_missing")
        return
    if not valid_score_population(assessment):
        raise ValueError("ordinary_score_population_invalid")
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    marker = assessment[MARKER]
    if (marker != population_marker(assessment, snapshot)
            or any(snapshot[k] != marker[k] for k in ("run_id", "repository", "commit_sha"))):
        raise ValueError("ordinary_score_snapshot_mismatch")
    identity = {k: snapshot.get(k) for k in ("run_id", "repository", "customer_id", "project_id",
                                              "commit_sha", "snapshot_id", "tree_sha")}
    sections = {s["id"]: s for s in assessment["sections"]}
    authenticated = False
    for control, key, validator in (
        ("architecture_debt", "architecture_receipt", ordinary_architecture_receipt.valid_receipt),
        ("velocity_complexity", "workflow_receipt", ordinary_workflow_receipt.valid_receipt),
    ):
        proof = sections[control]["score_input_provenance"]
        if proof["receipt_sha256"] is None:
            if not any(r.endswith("_receipt_untrusted") for r in proof["reasons"]):
                raise ValueError("ordinary_score_receipt_missing")
            continue
        receipt = repo.get(key)
        if (snapshot.get("status") != "attached" or repo.get("status") != "attached"
                or not validator(receipt, identity) or proof["receipt_sha256"] != receipt["digest"]
                or proof["receipt_status"] != receipt["status"]
                or proof["scope"] != {k: receipt[k] for k in ("eligible", "observed", "missing", "unsupported")}
                or repo.get("snapshot_tree_sha") != identity["tree_sha"]
                or repo.get("snapshot_commit_sha") != identity["commit_sha"]
                or any(repo.get(k) != identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "snapshot_id"))
                or repo.get("idempotent_reuse") is not False
                or (control == "architecture_debt" and receipt["facts"]
                    and receipt["facts"]["observation_sha256"] !=
                    repo["architecture_evidence"]["source_observation"]["observation_sha256"])):
            raise ValueError("ordinary_score_receipt_mismatch")
        if (control == "velocity_complexity" and authenticated
                and receipt["version"] != ordinary_workflow_receipt.VERSION):
            # Text-only receipts belong to their original readback contracts.
            raise ValueError("ordinary_score_ci_inputs_mismatch")
        if (control == "velocity_complexity" and proof["version"] == DELIVERY
                and receipt["version"] == ordinary_workflow_receipt.VERSION
                and receipt["status"] in ("incomplete", "unavailable")
                and not _matches_partial_ci(repo, sections["ci_cd"], receipt, stages)):
            raise ValueError("ordinary_score_ci_inputs_mismatch")
        if control == "velocity_complexity" and proof["version"] == DELIVERY and proof["ci_score"] is not None:
            retained = proof["ci_inputs"]
            inputs = _ci_inputs(receipt, sections["ci_cd"]["score_contract"]["version"])
            ci, _ = _replay_ci(proof, inputs, identity["commit_sha"])
            if (receipt["version"] not in (ordinary_workflow_receipt.TEXT_RECEIPT, ordinary_workflow_receipt.VERSION)
                    or receipt["status"] != "verified"
                    or (receipt["version"] == ordinary_workflow_receipt.VERSION
                        and not _matches_workflow_inventory(repo, receipt, stages))
                    or retained != inputs or ci != proof["ci_score"]):
                raise ValueError("ordinary_score_ci_inputs_mismatch")
        if (control == "velocity_complexity" and proof["version"] == LEGACY_DELIVERY
                and proof["accepted_score"] is not None):
            # Historical CI/CD could use a different sample. Replay the
            # verified workflow receipt with the original provider version.
            version = sections["ci_cd"]["score_contract"]["version"]
            ci, _ = _replay_ci(proof, _ci_inputs(receipt, version), identity["commit_sha"])
            if receipt["version"] != ordinary_workflow_receipt._LEGACY or ci != proof["ci_score"]:
                raise ValueError("ordinary_score_historical_ci_mismatch")
        if control == "architecture_debt" and proof["version"] in DECLARED_VERSIONS:
            from nico import declared_python_policy_v1 as declared

            declared.verify_stage(proof, receipt, repo, stages)
            authenticated = True
        if control == "architecture_debt" and "application_sha256" in proof:
            application = repo.get("architecture_approval")
            ledger = source.get("evidence_ledger_id")
            policy = matching_approval(receipt, ledger, application, scoring=False)
            if (policy is None
                    or proof["approval_sha256"] != application["approval_sha256"]
                    or ledger != stages["immutable_repository_snapshot"].get("evidence_ledger_id")
                    or ledger != stages["evidence_reconciliation_and_scoring"].get("evidence_ledger_id")
                    or proof["application_sha256"] != _digest(application)):
                raise ValueError("ordinary_score_approval_mismatch")
            authenticated = policy.acceptance_sha256 is not None
            # Reconstruct once. Only authenticated grades depend on today's
            # origin gate. Preserve abstentions and legacy projection rules.
            context = {**identity, "prior_stage_results": stages}
            if authenticated and proof["accepted_score"] is not None:
                if not _verified_origin(ordinary_architecture_receipt.evaluation_input(receipt, repo, context)):
                    raise ValueError("ordinary_score_observation_mismatch")
            elif not ordinary_architecture_receipt.verified_projection(receipt, repo, context):
                raise ValueError("ordinary_score_observation_mismatch")
            if authenticated and (not _bound_stages(stages, identity, ledger, scored=True)
                                  or not repo.get("evidence_id")
                                  or repo.get("commit_sha", identity["commit_sha"]) != identity["commit_sha"]
                                  or repo.get("evidence_ledger_id", ledger) != ledger):
                raise ValueError("ordinary_score_snapshot_mismatch")
