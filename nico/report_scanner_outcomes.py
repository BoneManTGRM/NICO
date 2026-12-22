"""Read-only summaries of verified, identity-bound scanner provenance. No scoring."""
from collections.abc import Mapping
import re

_COMPLETE = {"complete", "completed", "completed_clean", "completed_with_findings"}


def outcomes(assessment, identity=None):
    assurance = assessment.get("source_security_assurance") or {}
    if assurance.get("acquisition") in ("unavailable", "incomplete", "not_applicable"):
        return None
    provenance = assessment.get("nico_release_provenance")
    if not isinstance(provenance, Mapping):
        return None
    evidence = provenance.get("scanner_execution_evidence")
    if not isinstance(evidence, Mapping) or evidence.get("verification_status") != "verified":
        return None
    if not evidence.get("run_id") or not evidence.get("commit_sha"):
        return None
    if (evidence["run_id"] != provenance.get("assessment_run_id")
            or evidence["commit_sha"] != provenance.get("assessed_repository_commit")):
        return None
    if any(assessment[k] != evidence.get(k) for k in ("repository", "run_id", "commit_sha") if k in assessment):
        return None
    if identity is not None and any(identity.get(k) != evidence.get(k)
            for k in ("run_id", "commit_sha", "repository")):
        return None
    rows = evidence.get("scanner_records")
    if not isinstance(rows, list) or not rows or evidence.get("selected_scanner"):
        return None
    grouped = {k: [] for k in ("current", "ci", "failed", "timed_out", "other", "zero")}
    seen = set()
    for row in rows:
        if not isinstance(row, Mapping):
            return None
        name, status = row.get("scanner_name"), row.get("execution_status")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", name) or name in seen:
            return None
        seen.add(name)
        if row.get("inapplicability_evidence_verified") is True and row.get("applicable") is False:
            continue
        native = row.get("execution_evidence_verified") is True and row.get("execution_observed") is True
        retained = row.get("retained_ci_evidence_verified") is True and row.get("execution_observed") is False
        complete = (native and status in _COMPLETE and row.get("applicable") is not False
                    and row.get("output_capture_complete") is True and row.get("returncode_valid") is True
                    and row.get("timed_out") is False and row.get("output_truncated") is False)
        count = row.get("observed_finding_count")
        if complete and type(count) is int and count == 0 and status != "completed_with_findings":
            grouped["zero"].append(name)
        group = ("current" if complete else
                 "ci" if retained and status in _COMPLETE else
                 status if native and status in ("failed", "timed_out") else "other")
        grouped[group].append(name)
    return grouped


def display_records(canonical, records):
    """Qualify display copies only. Keep the raw scan and frozen provenance intact."""
    from nico.source_acquisition_truth import report_state

    assessment = canonical.get("assessment") or {}
    identity = canonical.get("identity") or {}
    stages = canonical.get("stage_summaries") or assessment.get("stage_summaries") or []
    state = report_state(stages, identity)
    assurance = canonical.get("source_security_assurance") or assessment.get("source_security_assurance") or {}
    if state is None and "acquisition" not in assurance:
        return records  # pre-contract renderings
    groups = outcomes(assessment, identity) if state == "complete" else None
    verified = set(groups["current"] + groups["ci"]) if groups else set()
    result = []
    for row in records:
        name = row.get("scanner_name") or row.get("tool") or row.get("scanner")
        if row.get("applicable") is not False:
            status = row.get("execution_state") or row.get("state") or row.get("status")
            if name not in verified:
                row = dict(row, completed=False, verified=False, verified_complete=False,
                           finding_count_unverified=True)
                if status in _COMPLETE or status in ("success", "passed", None):
                    row.update(state="unavailable", status="unavailable", execution_state="unavailable")
            elif name not in groups["zero"] and not row.get("findings"):
                row = dict(row, finding_count_unverified=True)
        result.append(row)
    return result


def failed_scan_boundary(spanish):
    return ("Un análisis fallido o con tiempo agotado no demuestra la ausencia de hallazgos."
            if spanish else "A failed or timed-out scan does not establish the absence of findings.")


def summary(grouped, spanish):
    if grouped is None:
        return ("Consulte los registros de cada analizador para conocer su resultado."
                if spanish else "See individual scanner records for execution outcomes.")
    parts = []
    for key, en, es in [
        ("current", "completed in this run", "completados en esta ejecución"),
        ("ci", "verified exact-commit CI results (not rerun)", "resultados de CI verificados para el commit (sin nueva ejecución)"),
        ("failed", "failed in this run", "fallidos en esta ejecución"),
        ("timed_out", "timed out in this run", "sin completar por tiempo agotado"),
        ("other", "other or unclassified", "otros o sin clasificar"),
    ]:
        names = grouped[key]
        if names:
            parts.append(f"{es if spanish else en}: {len(names)}" +
                         (f" ({', '.join(names)})" if key != "current" else ""))
    if not parts:
        return ("Ningún resultado aplicable." if spanish else "No applicable scanner outcomes.")
    text = ("Analizadores: " if spanish else "Scanners: ") + "; ".join(parts) + "."
    if grouped["failed"] or grouped["timed_out"]:
        text += " " + failed_scan_boundary(spanish)
    return text
