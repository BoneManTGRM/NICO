from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

import requests

from nico import ci_audit_receipt as bounded

from nico.scanner_worker_artifacts import normalize_scanner_worker_artifact, scanner_worker_evidence_notes

GITHUB_API = "https://api.github.com"
MAX_ARTIFACT_BYTES = 1_200_000
MAX_RUNS = 30
SCANNER_SECTION_IDS = ["dependency_health", "secrets_review", "static_analysis", "ci_cd"]


def _token() -> str:
    return os.getenv("NICO_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN") or ""


def _headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "NICO-scanner-artifact-scoring"}
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _repo(value: Any) -> str:
    repo = str(value or "").strip()
    repo = repo.replace("https://github.com/", "").replace("http://github.com/", "").replace("git@github.com:", "").replace(".git", "").strip("/")
    parts = repo.split("/")
    if len(parts) >= 2:
        repo = "/".join(parts[:2])
    return repo if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo) else ""


def _get_json(url: str, params: dict[str, Any] | None = None) -> Any | None:
    try:
        response = requests.get(url, headers=_headers(), params=params, timeout=25)
    except requests.RequestException:
        return None
    if response.status_code >= 400:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _artifact_files(repo: str, artifact_id: int) -> dict[str, Any]:
    try:
        response = requests.get(f"{GITHUB_API}/repos/{repo}/actions/artifacts/{artifact_id}/zip", headers=_headers(), timeout=30)
    except requests.RequestException:
        return {}
    if response.status_code >= 400 or len(response.content) > MAX_ARTIFACT_BYTES:
        return {}
    files: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            for name in archive.namelist():
                lower = name.lower()
                if not lower.endswith(".json"):
                    continue
                raw = archive.read(name)
                if len(raw) > MAX_ARTIFACT_BYTES:
                    continue
                text = raw.decode("utf-8", errors="replace")
                try:
                    files[lower.rsplit("/", 1)[-1]] = json.loads(text)
                except ValueError:
                    files[lower.rsplit("/", 1)[-1]] = {"raw_text": text[:4000]}
    except Exception:
        return {}
    return files


def scanner_artifact_access_status(repository: Any = "") -> dict[str, Any]:
    repo = _repo(repository or os.getenv("NICO_DEFAULT_REPOSITORY") or "")
    token_configured = bool(_token())
    if not repo:
        return {"status": "repo_unavailable", "token_configured": token_configured, "repository": "unavailable", "message": "Scanner artifact scoring needs an owner/name repository before it can inspect GitHub Actions artifacts."}
    if not token_configured:
        return {"status": "token_missing", "token_configured": False, "repository": repo, "message": "Set NICO_GITHUB_TOKEN or GITHUB_TOKEN in the deployed backend to let NICO read GitHub Actions artifacts for scoring."}
    data = _get_json(f"{GITHUB_API}/repos/{repo}/actions/runs", {"per_page": 1})
    if not isinstance(data, dict):
        return {"status": "api_unavailable", "token_configured": True, "repository": repo, "message": "GitHub Actions artifact metadata could not be read with the configured token."}
    return {"status": "ok", "token_configured": True, "repository": repo, "message": "GitHub Actions artifact metadata is accessible to the deployed backend."}


def _fetch_recent_artifacts(repo: str, commit: str = "") -> dict[str, Any]:
    if not _token() or not repo:
        return {}
    params = {"per_page": MAX_RUNS}
    if commit:
        params["head_sha"] = commit
    data = _get_json(f"{GITHUB_API}/repos/{repo}/actions/runs", params)
    runs = data.get("workflow_runs", []) if isinstance(data, dict) else []
    wanted_names = {"security-audit-evidence", "audit-evidence-results", "frontend-audit-results", "audit-results"}
    out: dict[str, Any] = {}
    for run in runs:
        if run.get("conclusion") not in {"success", "failure"}:
            continue
        run_id = run.get("id")
        if not run_id:
            continue
        artifacts_data = _get_json(f"{GITHUB_API}/repos/{repo}/actions/runs/{run_id}/artifacts")
        artifacts = artifacts_data.get("artifacts", []) if isinstance(artifacts_data, dict) else []
        for artifact in artifacts:
            name = str(artifact.get("name") or "").lower()
            if name not in wanted_names or name in out:
                continue
            files = _artifact_files(repo, int(artifact.get("id") or 0))
            if files:
                meta = {"workflow": run.get("name"), "conclusion": run.get("conclusion"),
                        "created_at": artifact.get("created_at"), "run_id": run_id, "files": files}
                if bounded.RECEIPT in files:
                    profile = {"security-audit-evidence": "security-audit", "audit-evidence-results": "audit-evidence"}.get(name)
                    head = run.get("head_commit") or {}
                    if (set(files) != {bounded.RECEIPT} or repo != "BoneManTGRM/NICO"
                            or run.get("conclusion") != "success" or run.get("head_sha") != commit
                            or head.get("id") != commit or not bounded.sha(commit, 40)
                            or not bounded.sha(head.get("tree_id"), 40)
                            or not profile or run.get("path") != f".github/workflows/{profile}.yml"):
                        continue
                    identity = {"repository": repo, "commit": commit, "tree": head["tree_id"],
                                "run_id": str(run_id), "attempt": str(run.get("run_attempt"))}
                    try:
                        meta["receipt_tools"] = bounded.validate(files[bounded.RECEIPT], profile, identity)
                    except (KeyError, TypeError, ValueError):
                        continue
                out[name] = meta
        if all(name in out for name in wanted_names):
            break
    return out


def _section(sections: list[dict[str, Any]], section_id: str) -> dict[str, Any] | None:
    return next((item for item in sections if item.get("id") == section_id), None)


def _append_unique(items: list[Any], value: str) -> None:
    if value not in items:
        items.append(value)


def _pip_count(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("dependencies"), list):
        return sum(len(item.get("vulns") or []) for item in data["dependencies"] if isinstance(item, dict))
    if isinstance(data.get("vulnerabilities"), list):
        return len(data["vulnerabilities"])
    return None


def _npm_count(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        vulns = metadata.get("vulnerabilities")
        if isinstance(vulns, dict) and "total" in vulns:
            return int(vulns.get("total") or 0)
    vulnerabilities = data.get("vulnerabilities")
    if isinstance(vulnerabilities, dict):
        return len(vulnerabilities)
    if isinstance(vulnerabilities, list):
        return len(vulnerabilities)
    return None


def _osv_count(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("results"), list):
        total = 0
        for item in data["results"]:
            if isinstance(item, dict):
                total += len(item.get("packages") or item.get("vulnerabilities") or [])
        return total
    if isinstance(data.get("vulnerabilities"), list):
        return len(data["vulnerabilities"])
    if str(data.get("status") or "").lower() in {"unavailable", "skipped"}:
        return None
    return 0


def _result_count(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    for key in ("results", "findings", "errors"):
        value = data.get(key)
        if isinstance(value, list):
            return len(value)
    if isinstance(data.get("finding_count"), int):
        return int(data["finding_count"])
    return None


def _eslint_count(data: Any) -> int | None:
    if isinstance(data, list):
        return sum(len(item.get("messages") or []) for item in data if isinstance(item, dict))
    if isinstance(data, dict) and isinstance(data.get("finding_count"), int):
        return int(data["finding_count"])
    return None


def _typescript_count(data: Any) -> int | None:
    if isinstance(data, dict):
        if isinstance(data.get("finding_count"), int):
            return int(data["finding_count"])
        status = str(data.get("status") or "").lower()
        if status in {"completed_clean", "completed", "success", "ok", "passed"}:
            return 0
    return None


def _credential_count(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    value = data.get("findings")
    if isinstance(value, list):
        return len(value)
    return None


def _gitleaks_count(data: Any) -> int | None:
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        if isinstance(data.get("finding_count"), int):
            return int(data["finding_count"])
        for key in ("findings", "results", "leaks"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
        if data.get("status") == "skipped":
            return None
    return None


def _trufflehog_count(data: Any) -> int | None:
    if isinstance(data, dict):
        if isinstance(data.get("finding_count"), int):
            return int(data["finding_count"])
        if str(data.get("status") or "").lower() == "unavailable":
            return None
    return _gitleaks_count(data)


def _tool_status(count: int | None, present: bool) -> str:
    if not present or count is None:
        return "unavailable"
    return "completed"


def _tool_record(name: str, count: int | None, source_run_id: Any, generated_at: str, present: bool) -> dict[str, Any]:
    payload = {
        "status": _tool_status(count, present),
        "finding_count": int(count or 0),
        "execution_source": "github_actions_artifact",
        "run_id": source_run_id,
        "generated_at": generated_at,
    }
    payload["artifact_hash"] = hashlib.sha256(json.dumps({"tool": name, **payload}, sort_keys=True).encode()).hexdigest()
    return payload


def _scanner_manifest_from_files(files: dict[str, Any], artifacts: dict[str, Any], repo: str) -> dict[str, Any]:
    explicit = files.get("scanner-worker-artifact.json")
    if isinstance(explicit, dict) and isinstance(explicit.get("tools"), dict):
        return explicit
    latest = next(iter(artifacts.values()), {}) if artifacts else {}
    run_id = latest.get("run_id")
    generated_at = str(latest.get("created_at") or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"))
    pip = files.get("pip-audit.json") or files.get("pip-audit-results.json")
    npm = files.get("npm-audit.json") or files.get("npm-audit-results.json")
    osv = files.get("osv-scanner.json")
    bandit = files.get("bandit.json")
    semgrep = files.get("semgrep.json")
    eslint = files.get("eslint.json")
    typescript = files.get("typescript-summary.json")
    gitleaks = files.get("gitleaks-summary.json") or files.get("gitleaks.json")
    trufflehog = files.get("trufflehog-summary.json") or files.get("trufflehog.json")
    counts = {
        "pip-audit": (_pip_count(pip), pip is not None),
        "npm-audit": (_npm_count(npm), npm is not None),
        "osv-scanner": (_osv_count(osv), osv is not None),
        "bandit": (_result_count(bandit), bandit is not None),
        "semgrep": (_result_count(semgrep), semgrep is not None),
        "eslint": (_eslint_count(eslint), eslint is not None),
        "typescript": (_typescript_count(typescript), typescript is not None),
        "gitleaks": (_gitleaks_count(gitleaks), gitleaks is not None),
        "trufflehog": (_trufflehog_count(trufflehog), trufflehog is not None),
    }
    return {
        "artifact_schema": "nico.scanner_worker.v1",
        "worker_execution_state": "completed",
        "repository": repo,
        "run_id": run_id,
        "generated_at": generated_at,
        "tools": {tool: _tool_record(tool, count, run_id, generated_at, present) for tool, (count, present) in counts.items()},
        "human_review_required": True,
    }


def _drop_resolved_dependency_findings(section: dict[str, Any]) -> None:
    resolved_markers = (
        "osv returned",
        "pip-audit artifact reported",
        "npm-audit artifact reported",
        "package.json exists but no javascript lockfile",
    )
    kept = [item for item in section.get("findings", []) or [] if not any(marker in str(item).lower() for marker in resolved_markers)]
    if len(kept) != len(section.get("findings", []) or []):
        section["findings"] = kept
        section.setdefault("evidence", [])
        _append_unique(section["evidence"], "Parsed clean dependency artifacts superseded earlier manifest-only dependency warnings for this run.")


def _drop_resolved_secret_findings(section: dict[str, Any]) -> None:
    resolved_markers = (
        "potential generic_secret_assignment",
        "secret-pattern hits found in fetched text files",
        "potential secret exposure requires",
    )
    for key in ("findings", "evidence"):
        section[key] = [item for item in section.get(key, []) or [] if not any(marker in str(item).lower() for marker in resolved_markers)]
    section.setdefault("evidence", [])
    _append_unique(section["evidence"], "Clean credential-scan and gitleaks artifacts downgraded generic token-name pattern matches as false-positive source-code signals for this run.")


def _lift_section(section: dict[str, Any], source: str, note: str, score: int = 88) -> None:
    section.setdefault("evidence", [])
    section.setdefault("findings", [])
    section.setdefault("unavailable", [])
    _append_unique(section["evidence"], note)
    sources = set(section.get("evidence_sources") or [])
    sources.add(source)
    section["evidence_sources"] = sorted(sources)
    if not section.get("findings"):
        section["score"] = max(int(section.get("score") or 0), score)
        section["status"] = "green"


def _flag_section(section: dict[str, Any], source: str, note: str, score_cap: int = 68) -> None:
    section.setdefault("findings", [])
    _append_unique(section["findings"], note)
    sources = set(section.get("evidence_sources") or [])
    sources.add(source)
    section["evidence_sources"] = sorted(sources)
    section["score"] = min(int(section.get("score") or 0), score_cap)
    section["status"] = "yellow"


def _mark_artifact_access_unavailable(sections: list[dict[str, Any]], status: dict[str, Any]) -> None:
    message = str(status.get("message") or "GitHub Actions artifact access is unavailable; scanner artifacts cannot affect scoring.")
    note = f"GitHub Actions artifact access unavailable: {message}"
    for section_id in SCANNER_SECTION_IDS:
        section = _section(sections, section_id)
        if section is not None:
            section.setdefault("unavailable", [])
            _append_unique(section["unavailable"], note)


def _attach_manifest_notes(sections: list[dict[str, Any]], manifest: dict[str, Any]) -> None:
    notes = scanner_worker_evidence_notes(manifest)
    mapping = {
        "dependency_health": "dependency tools completed",
        "static_analysis": "static tools completed",
        "secrets_review": "secret tools completed",
    }
    for section_id, marker in mapping.items():
        section = _section(sections, section_id)
        if not section:
            continue
        section.setdefault("evidence", [])
        section.setdefault("unavailable", [])
        for note in notes["evidence"]:
            if marker in note.lower():
                _append_unique(section["evidence"], note)
        for note in notes["unavailable"]:
            if section_id.split("_")[0] in note.lower() or (section_id == "secrets_review" and "secret" in note.lower()):
                _append_unique(section["unavailable"], note)


def apply_scanner_artifact_scoring(result: dict[str, Any]) -> dict[str, Any]:
    output = deepcopy(result)
    repo = _repo(output.get("repository") or output.get("source_scope"))
    sections = [item for item in output.get("sections", []) or [] if isinstance(item, dict)]
    access = scanner_artifact_access_status(repo)
    artifacts = {}
    if access.get("status") == "ok":
        commit = output.get("commit_sha") or output.get("snapshot_sha") or output.get("assessed_commit_sha")
        artifacts = _fetch_recent_artifacts(repo, commit) if bounded.sha(commit, 40) else _fetch_recent_artifacts(repo)
    if not artifacts:
        output["sections"] = sections
        output["scanner_artifact_summary"] = {"status": "artifact_access_unavailable" if access.get("status") != "ok" else "no_recent_artifacts", "artifact_sets": [], "files": [], "access": access, "rule": "Scanner artifacts can affect scores only when current parseable GitHub Actions artifacts are available."}
        _mark_artifact_access_unavailable(sections, access)
        return output

    deps = _section(sections, "dependency_health")
    secrets = _section(sections, "secrets_review")
    static = _section(sections, "static_analysis")
    ci = _section(sections, "ci_cd")

    files: dict[str, Any] = {}
    for artifact in artifacts.values():
        files.update(artifact.get("files") or {})

    # The full audit includes the dependency checks. Keep its single run authoritative.
    observed = next((artifacts[name] for name in ("security-audit-evidence", "audit-evidence-results")
                     if artifacts.get(name, {}).get("receipt_tools")), None)
    counts = {}
    if observed:
        identity = observed["files"][bounded.RECEIPT]["identity"]
        tools = {name: dict(item, status=item["status"] if item["capture_complete"] else "unavailable",
                            run_id=identity["run_id"], execution_source="github_actions_artifact")
                 for name, item in observed["receipt_tools"].items()}
        manifest = {"artifact_schema": "nico.scanner_worker.v1", "repository": repo, "run_id": identity["run_id"],
                    "identity": identity, "tools": tools, "human_review_required": True, "client_delivery_allowed": False}
        counts = {name: item["finding_count"] if item["status"] in bounded.COMPLETED else None
                  for name, item in tools.items()}
        files = observed["files"]
    else:
        manifest = _scanner_manifest_from_files(files, artifacts, repo)
    normalized_manifest = normalize_scanner_worker_artifact(manifest)
    output["scanner_worker_artifact"] = manifest
    output["scanner_worker_artifact_normalized"] = normalized_manifest
    output["scanner_worker_evidence_attached"] = True
    _attach_manifest_notes(sections, manifest)

    if deps is not None:
        pip = files.get("pip-audit.json") or files.get("pip-audit-results.json")
        npm = files.get("npm-audit.json") or files.get("npm-audit-results.json")
        osv = files.get("osv-scanner.json")
        pip_count = _pip_count(pip) if pip is not None else None
        npm_count = _npm_count(npm) if npm is not None else None
        osv_count = _osv_count(osv) if osv is not None else None
        if observed:
            pip_count = counts.get("pip-audit")
            npm_count = counts.get("npm-audit")
            osv_count = counts.get("osv-scanner")
        if pip_count == 0 and npm_count == 0 and osv_count == 0:
            _drop_resolved_dependency_findings(deps)
            _lift_section(deps, "dependency_intelligence", "Parsed GitHub Actions pip-audit, npm-audit, and OSV Scanner artifacts reported zero dependency vulnerabilities.", 90)
        elif pip_count == 0 and npm_count == 0:
            _drop_resolved_dependency_findings(deps)
            _lift_section(deps, "dependency_intelligence", "Parsed GitHub Actions pip-audit and npm-audit artifacts reported zero dependency vulnerabilities.", 90)
        elif pip_count is not None and pip_count > 0:
            _flag_section(deps, "dependency_intelligence", f"Parsed pip-audit artifact reported {pip_count} vulnerability finding(s).", 68)
        elif npm_count is not None and npm_count > 0:
            _flag_section(deps, "dependency_intelligence", f"Parsed npm-audit artifact reported {npm_count} vulnerability finding(s).", 64)
        elif osv_count is not None and osv_count > 0:
            _flag_section(deps, "dependency_intelligence", f"Parsed OSV Scanner artifact reported {osv_count} vulnerability finding(s).", 64)

    if secrets is not None:
        credential = files.get("credential-scan.json")
        gitleaks = files.get("gitleaks.json")
        gitleaks_summary = files.get("gitleaks-summary.json")
        trufflehog = files.get("trufflehog-summary.json") or files.get("trufflehog.json")
        credential_count = _credential_count(credential)
        gitleaks_count = _gitleaks_count(gitleaks)
        trufflehog_count = _trufflehog_count(trufflehog)
        if gitleaks_count is None:
            gitleaks_count = _gitleaks_count(gitleaks_summary)
        if observed:
            credential_count = counts.get("credential-scan")
            gitleaks_count = counts.get("gitleaks")
            trufflehog_count = counts.get("trufflehog")
        if credential_count == 0 and gitleaks_count == 0 and trufflehog_count == 0:
            _drop_resolved_secret_findings(secrets)
            _lift_section(secrets, "secret_scanning", "Parsed credential-scan, gitleaks, and trufflehog full-history artifacts reported zero credential findings.", 93)
        elif credential_count == 0 and gitleaks_count == 0:
            _drop_resolved_secret_findings(secrets)
            _lift_section(secrets, "secret_scanning", "Parsed credential-scan and gitleaks git-history artifacts reported zero credential findings.", 93)
        elif gitleaks_count is not None and gitleaks_count > 0:
            _flag_section(secrets, "secret_scanning", f"Parsed gitleaks artifact reported {gitleaks_count} git-history secret finding(s).", 60)
        elif trufflehog_count is not None and trufflehog_count > 0:
            _flag_section(secrets, "secret_scanning", f"Parsed trufflehog artifact reported {trufflehog_count} git-history secret finding(s).", 60)
        elif credential_count is not None and credential_count > 0:
            _flag_section(secrets, "secret_scanning", f"Parsed credential-scan artifact reported {credential_count} high-confidence credential finding(s).", 60)
        elif credential_count == 0:
            _drop_resolved_secret_findings(secrets)
            _lift_section(secrets, "secret_scanning", "Parsed credential-scan artifact reported zero high-confidence credential findings.", 90)

    if static is not None:
        bandit = files.get("bandit.json")
        semgrep = files.get("semgrep.json")
        eslint = files.get("eslint.json")
        typescript = files.get("typescript-summary.json")
        bandit_triage = files.get("bandit-triage.json")
        bandit_count = _result_count(bandit) if bandit is not None else None
        semgrep_count = _result_count(semgrep) if semgrep is not None else None
        eslint_count = _eslint_count(eslint) if eslint is not None else None
        typescript_count = _typescript_count(typescript) if typescript is not None else None
        if observed:
            bandit_count = counts.get("bandit")
            semgrep_count = counts.get("semgrep")
            eslint_count = counts.get("eslint")
            typescript_count = counts.get("typescript")
        if bandit_count == 0 and semgrep_count == 0 and eslint_count == 0 and typescript_count == 0:
            _lift_section(static, "static_analysis", "Parsed Bandit, Semgrep, ESLint, and TypeScript artifacts reported zero scanner findings.", 90)
        elif bandit_count and bandit_count > 0:
            if isinstance(bandit_triage, dict):
                static.setdefault("evidence", [])
                _append_unique(static["evidence"], "Bandit triage artifact attached: blocking={blocking}, needs_review={needs_review}, approved={approved}, candidate_false_positive={candidate_false_positive}.".format(**{key: int(bandit_triage.get(key) or 0) for key in ("blocking", "needs_review", "approved", "candidate_false_positive")}))
            _flag_section(static, "static_analysis", f"Parsed Bandit artifact reported {bandit_count} finding(s).", 70)
        elif semgrep_count and semgrep_count > 0:
            _flag_section(static, "static_analysis", f"Parsed Semgrep artifact reported {semgrep_count} finding(s).", 70)
        elif eslint_count and eslint_count > 0:
            _flag_section(static, "static_analysis", f"Parsed ESLint artifact reported {eslint_count} finding(s).", 70)
        elif typescript_count and typescript_count > 0:
            _flag_section(static, "static_analysis", f"Parsed TypeScript artifact reported {typescript_count} finding(s).", 70)

    if ci is not None:
        _lift_section(ci, "ci_artifacts", "Current GitHub Actions scanner artifact sets were fetched and parsed successfully.", 95)

    output["sections"] = sections
    output["scanner_artifact_summary"] = {"status": "parsed", "access": access, "artifact_sets": sorted(artifacts.keys()), "files": sorted(files.keys()), "scanner_manifest_attached": True, "normalized_missing_tools": normalized_manifest.get("missing_dependency_tools", []) + normalized_manifest.get("missing_static_tools", []) + normalized_manifest.get("missing_secret_tools", [])}
    return output
