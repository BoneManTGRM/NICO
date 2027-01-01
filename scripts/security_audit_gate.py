from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .security_source_dispositions import approved_indices_from_files
except ImportError:  # Standalone workflow invocation.
    from security_source_dispositions import approved_indices_from_files

VERSION = "nico.security_audit_gate.v2"
SEMGREP_BLOCKING_RULES = {
    "yaml.github-actions.security.run-shell-injection.run-shell-injection",
}
REQUIRED_TOOLS = {
    "pip-audit",
    "npm-audit",
    "bandit",
    "semgrep",
    "osv-scanner",
    "gitleaks",
    "trufflehog",
    "typescript",
    "credential-scan",
}


def _read_json(root: Path, name: str) -> tuple[Any, str | None]:
    path = root / name
    if not path.is_file() or path.stat().st_size == 0:
        return None, "artifact_missing_or_empty"
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="strict")), None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"artifact_invalid:{type(exc).__name__}"


def _read_json_lines(root: Path, name: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    path = root / name
    if not path.is_file():
        return None, "artifact_missing"
    try:
        raw = path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeError) as exc:
        return None, f"artifact_invalid:{type(exc).__name__}"
    findings: list[dict[str, Any]] = []
    for line_number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            return None, f"invalid_json_line:{line_number}"
        if not isinstance(item, dict):
            return None, f"unexpected_json_line_shape:{line_number}"
        findings.append(item)
    return findings, None


def _digest(root: Path, name: str) -> str | None:
    path = root / name
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _record(root: Path, artifact: str, status: str, count: int, **extra: Any) -> dict[str, Any]:
    return {
        "status": status,
        "finding_count": max(0, int(count)),
        "artifact": artifact,
        "artifact_hash": _digest(root, artifact),
        **extra,
    }


# Only reviewed runtime wheel digests with completed bilingual and historical
# qualification may enter this set. Never populate it from a scanner report.
_QUALIFIED_PILLOW_WHEELS: frozenset[str] = frozenset({
    "6ecba8f6934c6e55d051a291d0de6ad3581ff77e5ea1df71438252471a818406",
})
_BACKPORT_REQUIREMENTS = "8c48074c02c92f1e11d6c89dcbbeb9428ef346fc7c57148922a3bf893c089936"


def _pillow_backport(root: Path, requirements: list) -> dict:
    """Preserve raw findings. Bind remediation to the audited runtime itself."""
    from importlib import metadata
    import sys
    if __package__:
        from . import qualified_pillow
    else:
        import qualified_pillow

    advisory = "GHSA-rr9w-vmjp-9cg9"
    cve = "CVE-2026-137940"
    wheel = qualified_pillow.WHEEL
    digest = qualified_pillow.DIGEST
    held = {"advisory": advisory, "cve": cve, "status": "unverified"}

    def inventory(rows, scan):
        versions = {}
        hits = []
        for row in rows:
            name = re.sub(r"[-_.]+", "-", row["name"].lower())
            if name in versions or "skip_reason" in row or not isinstance(row["version"], str):
                raise ValueError("inventory")
            versions[name] = row["version"]
            if scan:
                if not isinstance(row["vulns"], list):
                    raise ValueError("coverage")
                for issue in row["vulns"]:
                    if {issue["id"], *issue["aliases"]} != {advisory, cve}:
                        raise ValueError("different-advisory")
                    hits.append((name, row["version"]))
        if scan and hits != [("pillow", "13.0.0")]:
            raise ValueError("finding-count")
        return hashlib.sha256("\n".join(sorted(k + "==" + v for k, v in versions.items())).encode()).hexdigest()

    try:
        archive = Path(os.environ.get("NICO_WHEEL_DIR", root)) / wheel
        if (_digest(archive.parent, wheel) != digest or sys.implementation.cache_tag != "cpython-311"
                or _digest(root, "requirements.txt") != _BACKPORT_REQUIREMENTS):
            return held
        runtime = json.loads((root / "pip-audit-runtime.json").read_bytes())
        observed = [{"name": d.metadata["Name"], "version": d.version} for d in metadata.distributions()]
        expected = "5224325b91b0db533c17c18ad9586b0591586239dc326886175aa0662926cfc2"
        if (inventory(requirements, True) != "b0737281b28d44776cc13b6aa1cd3d95558935f615c9aafc9587ede0d3582eb2"
                or inventory(runtime["dependencies"], True) != expected
                or inventory(observed, False) != expected):
            return held
        qualified_pillow.verify_install(archive)
        return {**held, "wheel_sha256": digest, "runtime_audit_sha256": _digest(root, "pip-audit-runtime.json"),
                "status": "qualified" if digest in _QUALIFIED_PILLOW_WHEELS else "pdf-qualification-held"}
    except Exception:
        return held


def _pip_audit(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "pip-audit.json")
    if error or not isinstance(data, dict) or not isinstance(data.get("dependencies"), list):
        return _record(root, "pip-audit.json", "unavailable", 0, reason=error or "unexpected_json_shape")
    vulnerabilities = sum(
        len(item.get("vulns") or []) for item in data["dependencies"] if isinstance(item, dict)
    )
    return _record(root, "pip-audit.json", "completed", vulnerabilities)


def _npm_audit(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "npm-audit.json")
    metadata = data.get("metadata") if isinstance(data, dict) else None
    counts = metadata.get("vulnerabilities") if isinstance(metadata, dict) else None
    if error or not isinstance(counts, dict):
        return _record(root, "npm-audit.json", "unavailable", 0, reason=error or "unexpected_json_shape")
    normalized = {
        level: int(counts.get(level) or 0)
        for level in ("info", "low", "moderate", "high", "critical", "total")
    }
    return _record(
        root,
        "npm-audit.json",
        "completed",
        normalized["total"],
        severity_counts=normalized,
    )


def _bandit(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "bandit.json")
    results = data.get("results") if isinstance(data, dict) else None
    triage, triage_error = _read_json(root, "bandit-triage.json")
    if error or not isinstance(results, list) or data.get("errors") or triage_error or not isinstance(triage, dict):
        return _record(
            root,
            "bandit.json",
            "unavailable",
            0,
            reason=error or triage_error or "unexpected_json_shape",
        )
    return _record(
        root,
        "bandit.json",
        "completed",
        len(results),
        blocking=int(triage.get("blocking") or 0),
        needs_review=int(triage.get("needs_review") or 0),
        candidate_false_positive=int(triage.get("candidate_false_positive") or 0),
        triage_artifact_hash=_digest(root, "bandit-triage.json"),
    )


def semgrep_diagnostic_count(data: dict[str, Any]) -> int:
    # The CLI also reports unfinished analysis outside the top-level errors.
    timing = data.get("time", {})
    timeouts = timing.get("fixpoint_timeouts", []) if isinstance(timing, dict) else None
    if not isinstance(timeouts, list) or any(not isinstance(item, dict) for item in timeouts):
        raise ValueError("invalid-semgrep-timing")
    return len(data["errors"]) + len(timeouts)


def _semgrep(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "semgrep.json")
    results = data.get("results") if isinstance(data, dict) else None
    errors = data.get("errors") if isinstance(data, dict) else None
    if error or not isinstance(results, list) or not isinstance(errors, list):
        return _record(root, "semgrep.json", "unavailable", 0, reason=error or "unexpected_json_shape")
    try:
        diagnostics = semgrep_diagnostic_count(data)
    except ValueError:
        return _record(root, "semgrep.json", "unavailable", len(results),
                       reason="invalid-semgrep-timing", capture_complete=False)
    fatal_errors = [
        item
        for item in errors
        if isinstance(item, dict)
        and str(item.get("level") or "").lower() in {"error", "fatal"}
    ]
    blocking_items: list[dict[str, str]] = []
    review_items: list[dict[str, str]] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        check_id = str(result.get("check_id") or "unknown")
        path = str(result.get("path") or "")
        evidence = {"check_id": check_id, "path": path}
        if check_id in SEMGREP_BLOCKING_RULES:
            blocking_items.append(evidence)
        else:
            review_items.append(evidence)
    status = "completed" if not fatal_errors else "failed"
    return _record(
        root,
        "semgrep.json",
        status,
        len(results),
        scanner_error_count=len(fatal_errors),
        diagnostic_count=diagnostics,
        capture_complete=not diagnostics,
        blocking=len(blocking_items),
        needs_review=len(review_items),
        blocking_items=blocking_items[:50],
    )


def _osv(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "osv-scanner.json")
    if error or not isinstance(data, dict) or not isinstance(data.get("results"), list):
        reason = data.get("reason") if isinstance(data, dict) else None
        return _record(
            root,
            "osv-scanner.json",
            "unavailable",
            0,
            reason=reason or error or "unexpected_json_shape",
        )
    count = 0
    for result in data["results"]:
        if not isinstance(result, dict):
            continue
        for package in result.get("packages") or []:
            if isinstance(package, dict):
                count += len(package.get("vulnerabilities") or [])
    return _record(
        root,
        "osv-scanner.json",
        "completed",
        count,
        disposition="supplemental_review_required" if count else "completed_clean",
    )


def _summary_tool(root: Path, summary_name: str) -> dict[str, Any]:
    data, error = _read_json(root, summary_name)
    if error or not isinstance(data, dict):
        return _record(root, summary_name, "unavailable", 0, reason=error or "unexpected_json_shape")
    return _record(
        root,
        summary_name,
        str(data.get("status") or "unavailable"),
        int(data.get("finding_count") or 0),
    )


def _known_public_signing_fingerprint(finding: dict[str, Any]) -> bool:
    """Disposition reviewed immutable observations, never a class of keys.

    Native artifact 10731003280 identifies this exact line in commit 684e5af5.
    That line contains LLVM's PUBLIC signing-key fingerprint, independently
    published at https://apt.llvm.org/#install (6084 F3CF ... AF4F 7421).
    The scanner redacts its value, so require the immutable source locator and
    complete matching context. New commits/paths/rules/values still block.
    """
    locations = {
        ('684e5af5074c6e1c0cf4b67fa263b0d79b8beabf', 'docker/assessment-llvm17.lock.json'),
        # PR #1641 merge commit. Git blob 67382f0bc1cc596affc6ce191ff1308fc804b67d
        # is byte-identical to the independently reviewed source commit above.
        ('0f14a8dba3c0fa6d11d982e007492a7f543ccfb7', 'docker/assessment-llvm17.lock.json'),
        # Audit artifact 11372481459: SDK lock bytes SHA256 76385517f23a58851167a04ef5ba1697
        # 830fe62e569acdf804eec708e063260b contain the same apt.llvm.org public fingerprint.
        ('3de83e0c61d53b3f0fbfe284c764701cbb08d506', 'docker/assessment-clang-header-sdk.lock.json'),
    }
    commit = str(finding.get('Commit') or '')
    path = str(finding.get('File') or '')
    expected = {
        'File': path, 'RuleID': 'generic-api-key',
        'Secret': 'REDACTED', 'Match': 'llvm_signing_key_fingerprint": "REDACTED"',
        'Fingerprint': commit + ':' + path + ':generic-api-key:5',
        'StartLine': 5, 'EndLine': 5, 'StartColumn': 5, 'EndColumn': 77,
    }
    return ((commit, path) in locations
            and all(type(finding.get(key)) is type(value) and finding[key] == value
                    for key, value in expected.items())
            and finding.get('Verified', False) is False)


def _known_public_cppcheck_source_blob(finding: dict[str, Any]) -> bool:
    """Disposition one public upstream Git blob SHA recorded as evidence.

    Security audit artifact 10832023290 identifies the exact redacted Gitleaks
    observation created by PR1641 commit 923d5b92. The value is the public
    Git blob identity for Cppcheck's pinned tokenlist.cpp source, not a secret.
    Require the full immutable source locator so no adjacent hash-like value
    or future observation is approved by class.
    """
    commits = {
        '923d5b92254f73aa297bb1f00c9929236125853f',
        # PR #1641 merge commit. Git blob 864964ea32bed282e5a9100f47688ef38665d030
        # is byte-identical to the independently reviewed source commit above.
        '0f14a8dba3c0fa6d11d982e007492a7f543ccfb7',
    }
    commit = str(finding.get('Commit') or '')
    path = 'docs/evidence/pr1641-placement-ast-20260924/verification.json'
    expected = {
        'File': path, 'RuleID': 'generic-api-key',
        'Secret': 'REDACTED', 'Match': 'upstream_tokenlist_git_blob": "REDACTED"',
        'Fingerprint': commit + ':' + path + ':generic-api-key:45',
        'StartLine': 45, 'EndLine': 45, 'StartColumn': 5, 'EndColumn': 76,
    }
    return (commit in commits
            and all(type(finding.get(key)) is type(value) and finding[key] == value
                    for key, value in expected.items())
            and finding.get('Verified', False) is False)


def _known_public_cppcheck_source_digest(finding: dict[str, Any]) -> bool:
    """Retain six reviewed source digests, bound to immutable observations.

    Audit run 38305087110 reported these two maps. Fresh Python-only derivation
    from pinned upstream source reproduced all six SHA256 values and both
    grammar receipts. See docs/evidence/security-audit-cpp-source-digests-20261012.md.
    Redacted values are accepted only at the exact reviewed commit/path/position;
    new commits, changed values, other rules and verified credentials still block.
    """
    locations = {
        '6eff8889db11a3ab31c3b04f5af053edb542d6e8':
            'docs/evidence/cppcheck-composed-runtime-20261012/fixed-final-source-sha256.json',
        'fc9a0a75ac2cdd614304d7483eb8cbaf3b161b01':
            'docs/evidence/cppcheck-pr1712-ast-integration-20261012/composed-source-sha256.json',
    }
    commit = finding.get('Commit')
    if not isinstance(commit, str) or commit not in locations:
        return False
    path = locations[commit]
    for name, line, end in (('token.cpp', 8, 86), ('tokenize.cpp', 9, 89), ('tokenlist.cpp', 10, 90)):
        expected = {
            'File': path, 'RuleID': 'generic-api-key', 'Secret': 'REDACTED',
            'Match': name + '\": \"REDACTED\"',
            'Fingerprint': f'{commit}:{path}:generic-api-key:{line}',
            'StartLine': line, 'EndLine': line, 'StartColumn': 9, 'EndColumn': end,
        }
        if (all(type(finding.get(key)) is type(value) and finding[key] == value
                for key, value in expected.items())
                and finding.get('Verified', False) is False):
            return True
    return False


def _known_reviewed_native_source_hash(finding: dict[str, Any]) -> bool:
    """Retain eleven owner-reviewed immutable source hashes; see evidence note.

    These observations have no Verified field. Do not infer absence from a
    false-like value, or approve other matches sharing a fingerprint.
    """
    if "Verified" in finding:
        return False
    observations = (
        ('e14c620a321c12b168d0ad2cd3c1fb78bc111a1c', 'scripts/native_stage_counters/specialization_groups.py', 15, 11, 88, "token.cpp': 'REDACTED'"),
        ('63f4e03068a386eddda4dc31c41e9f5d4b24579d', 'scripts/native_stage_counters/specialization_groups.py', 15, 11, 88, "token.cpp': 'REDACTED'"),
        ('c2b3ba6045f2b3751108a40f95677c8e9d8c50cc', 'docs/evidence/cpp-stage-counters-local/README.md', 18, 11, 92, 'tokenizer SHA256:REDACTED'),
        ('c2b3ba6045f2b3751108a40f95677c8e9d8c50cc', 'scripts/native_stage_counters/instrument.py', 16, 11, 91, "tokenize.cpp': 'REDACTED'"),
        ('63f4e03068a386eddda4dc31c41e9f5d4b24579d', 'scripts/native_stage_counters/owned_regressions.py', 21, 35, 115, "tokenize.cpp': 'REDACTED'"),
        ('63f4e03068a386eddda4dc31c41e9f5d4b24579d', 'scripts/native_stage_counters/owned_regressions.py', 21, 123, 200, "token.cpp': 'REDACTED'"),
        ('63f4e03068a386eddda4dc31c41e9f5d4b24579d', 'scripts/native_stage_counters/owned_regressions.py', 21, 208, 289, "tokenlist.cpp': 'REDACTED'"),
        ('e14c620a321c12b168d0ad2cd3c1fb78bc111a1c', 'scripts/native_stage_counters/owned_regressions.py', 21, 35, 115, "tokenize.cpp': 'REDACTED'"),
        ('e14c620a321c12b168d0ad2cd3c1fb78bc111a1c', 'scripts/native_stage_counters/owned_regressions.py', 21, 123, 200, "token.cpp': 'REDACTED'"),
        ('e14c620a321c12b168d0ad2cd3c1fb78bc111a1c', 'scripts/native_stage_counters/owned_regressions.py', 21, 208, 289, "tokenlist.cpp': 'REDACTED'"),
        ('c2b3ba6045f2b3751108a40f95677c8e9d8c50cc', 'scripts/native_stage_counters/binding.py', 12, 11, 91, "tokenize.cpp': 'REDACTED'"),
    )
    for commit, path, line, start, end, context in observations:
        expected = {
            "Commit": commit, "File": path, "RuleID": "generic-api-key",
            "Secret": "REDACTED", "Match": context,
            "Fingerprint": f"{commit}:{path}:generic-api-key:{line}",
            "StartLine": line, "EndLine": line,
            "StartColumn": start, "EndColumn": end,
        }
        if all(type(finding.get(key)) is type(value) and finding[key] == value
               for key, value in expected.items()):
            return True
    return False


def _gitleaks(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "gitleaks.json")
    summary, summary_error = _read_json(root, "gitleaks-summary.json")
    if (
        error
        or not isinstance(data, list)
        or summary_error
        or not isinstance(summary, dict)
        or str(summary.get("status") or "") != "completed"
    ):
        return _record(
            root,
            "gitleaks.json",
            "unavailable",
            0,
            reason=error or summary_error or "unexpected_json_shape",
        )

    blocking = 0
    approved_test_placeholders = 0
    approved_public_verifiers = 0
    approved_public_signing_fingerprints = 0
    approved_public_source_hashes = 0
    triage: list[dict[str, Any]] = []
    reviewed_source_indices = approved_indices_from_files(root, data, summary)
    source_metadata = approved_indices_from_files(root, data, summary, source_metadata=True)
    for finding_index, finding in enumerate(data):
        if not isinstance(finding, dict):
            blocking += 1
            continue
        path = str(finding.get("File") or "")
        rule = str(finding.get("RuleID") or "")
        secret = str(finding.get("Secret") or "")
        approved_test_placeholder = (
            path.startswith("tests/")
            and rule == "generic-api-key"
            and secret == "REDACTED"
        )
        approved_public_verifier = (
            path == "nico/admin_security.py"
            and rule == "generic-api-key"
            and secret == "REDACTED"
            and str(finding.get("Match") or "").startswith(
                'DEPLOYED_SARA_OPERATOR_PASSWORD_SHA256 = "'
            )
        )
        approved = approved_test_placeholder or approved_public_verifier
        if approved_test_placeholder:
            approved_test_placeholders += 1
            disposition = "approved_test_placeholder"
        elif approved_public_verifier:
            approved_public_verifiers += 1
            disposition = "approved_public_verifier_digest"
        elif _known_public_signing_fingerprint(finding):
            approved_public_signing_fingerprints += 1
            disposition = "approved_public_signing_fingerprint"
        elif finding_index in source_metadata:
            disposition = "approved_nonsecret_source_metadata"
        elif (_known_public_cppcheck_source_blob(finding)
              or _known_public_cppcheck_source_digest(finding)
              or _known_reviewed_native_source_hash(finding)
              or finding_index in reviewed_source_indices):
            approved_public_source_hashes += 1
            disposition = "approved_public_source_hash"
        else:
            blocking += 1
            disposition = "blocking"
        triage.append(
            {
                "fingerprint": str(finding.get("Fingerprint") or ""),
                "file": path,
                "line": finding.get("StartLine"),
                "rule_id": rule,
                "disposition": disposition,
            }
        )
    return _record(
        root,
        "gitleaks.json",
        "completed",
        len(data),
        blocking=blocking,
        needs_review=0,
        approved_test_placeholders=approved_test_placeholders,
        approved_public_verifiers=approved_public_verifiers,
        **({'approved_public_signing_fingerprints': approved_public_signing_fingerprints}
           if approved_public_signing_fingerprints else {}),
        **({'approved_nonsecret_source_metadata': len(source_metadata)} if source_metadata else {}),
        **({'approved_public_source_hashes': approved_public_source_hashes}
           if approved_public_source_hashes else {}),
        triage=triage[:200],
        summary_artifact_hash=_digest(root, "gitleaks-summary.json"),
    )


def _trufflehog_source_path(finding: dict[str, Any]) -> str:
    metadata = finding.get("SourceMetadata")
    data = metadata.get("Data") if isinstance(metadata, dict) else None
    git = data.get("Git") if isinstance(data, dict) else None
    return str(git.get("file") or "") if isinstance(git, dict) else ""


def _trufflehog_raw_digest(finding: dict[str, Any]) -> str | None:
    # Legacy raw artifacts keep their original exact-byte dispositions.
    if "Raw" in finding:
        return hashlib.sha256(str(finding.get("Raw") or "").encode()).hexdigest()
    if finding.get("SanitizationSchema") == "nico.security-audit.trufflehog.finding.v1":
        digest = finding.get("RawSHA256")
        if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            return digest
    return None


def _approved_review_pdf_service_occurrence(finding: dict[str, Any]) -> bool:
    """Owner-approved nonsecret occurrence; every provenance field is required."""
    metadata = finding.get("SourceMetadata")
    data = metadata.get("Data") if isinstance(metadata, dict) else None
    git = data.get("Git") if isinstance(data, dict) else None
    return bool(
        isinstance(git, dict)
        and type(git.get("commit")) is str
        and git["commit"] in {
            "d1c08f7c502aefe922b65948d5e7d998a56342bb",
            "a0163677a6c1a993a9eb26707472653f656e3d53",
        }
        and git.get("file") == "docs/evidence/review-pdf-preparation-slice1-20261014/README.md"
        and type(git.get("line")) is int and git["line"] == 15
        and finding.get("DetectorName") == "RailwayApp"
        and type(finding.get("DetectorType")) is int and finding["DetectorType"] == 999
        and finding.get("Verified") is False
        and _trufflehog_raw_digest(finding)
        == "55a16aefae99e52dade482f9cecc291d6b5b5a97a92910132fcaa43f9ec8e6c5"
    )


# Exact historical matches verified against the checked-in workflow text:
# scanner-live-contracts uses a JSON report basename; provider-live-acceptance
# uses the identifier of a GitHub Actions secret reference, never its value.
# Match only complete sanitized rows, not repetitions or another occurrence.
_HISTORICAL_GITLAB_NONSECRET = {
    ("3bd5eedfc6b22e61b6cc56f52b3264659bbc8e8a", ".github/workflows/scanner-live-contracts.yml", 132):
        ("d829e01aaae071ec92bf29d73dc77cb66afe7b8b86f82d928b216bab110ece28", "approved_nonsecret_receipt_filename"),
    ("cbcecb5d9ee98d74c53f52db9e1ab5bf9132f7f0", ".github/workflows/scanner-live-contracts.yml", 132):
        ("d829e01aaae071ec92bf29d73dc77cb66afe7b8b86f82d928b216bab110ece28", "approved_nonsecret_receipt_filename"),
    ("cbcecb5d9ee98d74c53f52db9e1ab5bf9132f7f0", ".github/workflows/provider-live-acceptance.yml", 112):
        ("054aa6d3a6bfe51b0e3d991fdcf2029a256c19eceed8c90b5408143bde630760", "approved_nonsecret_secret_reference_name"),
    # Two exact historical workflow occurrences reviewed as reference names, not values.
    ("05fdc99a9b14f2b4d0236d7745daaa9ab0b81e82", ".github/workflows/provider-live-acceptance.yml", 112):
        ("054aa6d3a6bfe51b0e3d991fdcf2029a256c19eceed8c90b5408143bde630760", "approved_nonsecret_secret_reference_name"),
    ("e7be6f32ead86812560954af56307efcb65b35d1", ".github/workflows/provider-live-acceptance.yml", 115):
        ("054aa6d3a6bfe51b0e3d991fdcf2029a256c19eceed8c90b5408143bde630760", "approved_nonsecret_secret_reference_name"),
    # Audit run 48666150243 matched this exact unverified reference-name row.
    ('5513ccdb5d58fba37812a861a0dd6cf12d1b87ae', '.github/workflows/provider-live-acceptance.yml', 197):
        ('054aa6d3a6bfe51b0e3d991fdcf2029a256c19eceed8c90b5408143bde630760', 'approved_nonsecret_secret_reference_name'),
    # PR #1945 full-history replay. Blob 128d8fd70e65be8807e8a0c212ad3501f7619baa
    # contains the same literal Actions reference name at this distinct site.
    ("ba20c3cac42538edddeb49497f4e25db089187fd", ".github/workflows/provider-live-acceptance.yml", 118):
        ("054aa6d3a6bfe51b0e3d991fdcf2029a256c19eceed8c90b5408143bde630760", "approved_nonsecret_secret_reference_name"),
}


def _historical_gitlab_nonsecret(finding: dict[str, Any]) -> tuple[str, str, int] | None:
    metadata = finding.get("SourceMetadata")
    data = metadata.get("Data") if isinstance(metadata, dict) else None
    git = data.get("Git") if isinstance(data, dict) else None
    if not isinstance(git, dict):
        return None
    commit, path, line = git.get("commit"), git.get("file"), git.get("line")
    if type(commit) is not str or type(path) is not str or type(line) is not int:
        return None
    key = (commit, path, line)
    match = _HISTORICAL_GITLAB_NONSECRET.get(key)
    if match is None or finding != {
        "SanitizationSchema": "nico.security-audit.trufflehog.finding.v1",
        "DetectorName": "Gitlab", "DetectorType": 9, "Verified": False,
        "RawSHA256": match[0],
        "SourceMetadata": {"Data": {"Git": {"commit": commit, "file": path, "line": line}}},
    }:
        return None
    return key


def _valid_sanitized_trufflehog_finding(finding: dict[str, Any]) -> bool:
    """Validate the retained field allowlist without changing dispositions."""
    allowed = {"SanitizationSchema", "DetectorName", "DetectorType", "Verified", "RawSHA256", "SourceMetadata"}
    metadata = finding.get("SourceMetadata")
    data = metadata.get("Data") if isinstance(metadata, dict) else None
    git = data.get("Git") if isinstance(data, dict) else None
    return (
        set(finding) <= allowed
        and finding.get("SanitizationSchema") == "nico.security-audit.trufflehog.finding.v1"
        and isinstance(finding.get("DetectorName"), str)
        and isinstance(finding.get("Verified"), bool)
        and ("DetectorType" not in finding or type(finding["DetectorType"]) is int)
        and _trufflehog_raw_digest(finding) is not None
        and isinstance(metadata, dict) and set(metadata) == {"Data"}
        and isinstance(data, dict) and set(data) == {"Git"}
        and isinstance(git, dict) and set(git) <= {"file", "commit", "line"}
        and all(isinstance(git[key], str) for key in ("file", "commit") if key in git)
        and ("line" not in git or type(git["line"]) is int)
    )


def _valid_sanitized_trufflehog_capture(
    root: Path, findings: list[dict[str, Any]] | None, summary: Any,
) -> bool:
    """Check capture integrity; completed captures have additional requirements."""
    sanitized = isinstance(summary, dict) and summary.get("schema") == "nico.security-audit.trufflehog.capture.v1"
    summary_allowed = {
        "schema", "scanner", "status", "finding_count", "artifact_present", "history_depth",
        "exit_code", "invalid_json_lines", "live_credential_verification", "raw_capture_sha256",
        "sanitized_artifact_sha256", "raw_candidate_bodies_retained",
    }
    valid = (
        sanitized and isinstance(findings, list)
        and set(summary) == summary_allowed and summary.get("scanner") == "trufflehog"
        and summary.get("sanitized_artifact_sha256") == _digest(root, "trufflehog.json")
        and type(summary.get("finding_count")) is int
        and summary["finding_count"] == len(findings)
        and summary.get("live_credential_verification") is False
        and summary.get("raw_candidate_bodies_retained") is False
        and summary.get("history_depth") == "full"
        and type(summary.get("invalid_json_lines")) is int
        and summary["invalid_json_lines"] >= 0
        and type(summary.get("exit_code")) is int
    )
    if not valid:
        return False
    for finding in findings:
        if not _valid_sanitized_trufflehog_finding(finding):
            return False
    if summary.get("status") == "completed":
        raw_digest = summary.get("raw_capture_sha256")
        return (
            summary["invalid_json_lines"] == 0 and summary["exit_code"] in {0, 183}
            and summary.get("artifact_present") is True
            and isinstance(raw_digest, str) and len(raw_digest) == 64
            and all(c in "0123456789abcdef" for c in raw_digest)
        )
    return True


def _blocked_trufflehog_history(root: Path, commits: list[object]) -> dict[str, object]:
    """Report closed aggregate provenance; never change the audit gate result."""
    report: dict[str, object] = {"trufflehog_blocking_observation_history": "indeterminate",
                                 "checkout_binding": "unverified", "indeterminate_reasons": []}
    if (not 1 <= len(commits) <= 4 or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("GITHUB_EVENT_NAME") != "pull_request"):
        report["indeterminate_reasons"] = ["outside_diagnostic_scope"]
        return report
    is_sha = lambda value: isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None

    def git(*args: str):
        return subprocess.run(["git", *args], cwd=root, check=False, timeout=2,
                              env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    try:
        with Path(os.environ["GITHUB_EVENT_PATH"]).open("rb") as stream:
            data = stream.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError("event_too_large")
        pr = json.loads(data)["pull_request"]
        base, head, merge = pr["base"]["sha"], pr["head"]["sha"], os.environ["GITHUB_SHA"]
        if not all(is_sha(value) for value in (base, head, merge)):
            raise ValueError("invalid_event_identity")
        checkout = git("rev-list", "--parents", "-n", "1", "HEAD")
        if checkout.returncode != 0 or checkout.stdout.split() != [merge, base, head]:
            raise ValueError("checkout_binding_mismatch")
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        report["indeterminate_reasons"] = ["checkout_binding_unavailable"]
        return report

    report["checkout_binding"] = "verified"
    reasons = set()
    groups = set()
    outside: dict[str, int] = {}
    valid_commits = {value for value in commits if is_sha(value)}
    if any(value == "Staged" for value in commits):
        reasons.add("scanner_index_observation")
    if not all(is_sha(value) or value == "Staged" for value in commits):
        reasons.add("observation_commit_unavailable")
    for oid in valid_commits:
        if oid == merge:
            reasons.add("test_merge_observation")
            continue
        try:
            base_status = git("merge-base", "--is-ancestor", oid, base).returncode
            if base_status == 0:
                groups.add("base_history_only")
            elif base_status == 1:
                head_status = git("merge-base", "--is-ancestor", oid, head).returncode
                if head_status == 0:
                    groups.add("pr_history_only")
                elif head_status == 1:
                    reasons.add("outside_base_and_pr_history")
                    outside[oid] = commits.count(oid)
                else:
                    reasons.add("ancestry_unavailable")
            else:
                reasons.add("ancestry_unavailable")
        except (OSError, ValueError, subprocess.SubprocessError):
            reasons.add("ancestry_unavailable")
    if outside:
        # Match local ref containment only. Counts can overlap across ref types
        # and must not be interpreted as original scan provenance.
        selectors = {
            "local_branch": ("refs/heads/",),
            "tag": ("refs/tags/",),
            "remote_tracking": ("refs/remotes/",),
            "other_ref": ("--exclude=refs/heads/*", "--exclude=refs/tags/*",
                          "--exclude=refs/remotes/*", "refs/"),
        }
        counts = dict.fromkeys((*selectors, "no_visible_ref", "ref_type_unavailable"), 0)
        for oid, observations in outside.items():
            matches = []
            try:
                for category, selector in selectors.items():
                    result = git("for-each-ref", f"--contains={oid}", "--count=1", "--format=1", *selector)
                    if result.returncode != 0 or result.stdout not in ("", "1\n"):
                        raise ValueError("ref_type_unavailable")
                    if result.stdout:
                        matches.append(category)
            except (OSError, ValueError, subprocess.SubprocessError):
                matches = ["ref_type_unavailable"]
            for category in matches or ["no_visible_ref"]:
                counts[category] += observations
        report["outside_observations"] = sum(outside.values())
        report["local_ref_containment_counts"] = counts
    if reasons:
        report["indeterminate_reasons"] = sorted(reasons)
    elif groups:
        report["trufflehog_blocking_observation_history"] = groups.pop() if len(groups) == 1 else "mixed"
    return report


# Published source and engine. The sorted, complete sanitized rows bind the
# original Git commit, path, line, detector/type, verified flag, fingerprint
# and multiplicity, including repeated observations inside nested archives.
_ENGINE_SOURCE_COMMIT = "3daaee356fa3fc977bc88c8ebf19693f4371f659"
_ENGINE_HISTORY_SHA256 = "e3817d5378b54f86967a782b0ff127e5f7e9c347caa63c4648f8683024acf0f1"


def _engine_history(rows: list[dict[str, Any]]) -> dict[str, Any]:
    records = sorted(
        json.dumps(row, sort_keys=True, separators=(",", ":"))
        for row in rows
        if row["SourceMetadata"]["Data"]["Git"].get("commit") == _ENGINE_SOURCE_COMMIT
    )
    if not records:
        return {}
    return {"count": len(records), "sha256": hashlib.sha256("\n".join(records).encode()).hexdigest()}


# Semgrep 9240f708 and OCaml source archives pinned by opam-repository
# 14999191. These are test inputs, including real published test keys.
# Apply only inside the full 177-row commitment below. Keep discovery,
# verified-secret rejection and material history accounting unchanged.
_ENGINE_FIXTURES = {
    "06ce56cfbd69e395fa509c437b5b56046c8e37c594bb2fab9db2d7def118c5f1",  # regression.ml
    "0a89fdd33fb12f84f3bbe78e32c99116f190a30716854cf03377fb6b4666699c",  # priv_p521.pem
    "0c989e0a934bb609a0f1cc0c955bc035f881b4bad3e8c4350c3387a6285f934a",  # server.key
    "2a0cd2dca56a0c963f8828b334ac1ec032e448251d58830b515a89ce01821ffb",  # metavar_pattern_generic_gibberish.js
    "58369e2add94552ec6130b92876a12162758da0bea7848fc9e07e72402d68c57",  # awa_test_rsa
    "7e3192866484ede752c990844d0976fe67b9cdd2a679a8ae22612d2b6d644b55",  # priv_p256_2.pem
    "8402a4345ec44297cf7bc6d43528e263fb844010a9d2fe7293fcff9cfff843b8",  # priv_p256.pem
    "9ca5a0fad75f22b518f4e69d07686c32ab821ce45922077949674f6f7b3f17d6",  # gcloud.pem
    "afb7bf35b62cb564cce2861247571bbd9765e77afa37d2b610122fcae0cc08fd",  # priv_p384.pem
    "b0fb0795e6b892741156f524299c4495b1c064e06b8d742aabd498554277cc8e",  # rsa_priv.pem
    "b36d93c62835b96e8ea900c893dafcdb3dc06fd4f95d7369da490821e3d98277",  # server.key
    "ba7861d852e28fe5e9a53ff2a07d38ed544e997b4889c753d76aeb14a2aa56a5",  # foo
    "deddbdbed99954a7c077ffb184c7b2067a2f664e5dfcf71488e6e480fba2b76c",  # awa_test_rsa
    "fa82a48326a9203aea92c1da9b1484cea708b53c630e39c21e1112b1f64838be",  # openssl_2048.pem
    "fc72431a1f21aefa60b9375768d4b0b714f8c4cbb42802a7c0e54ddb9828d6c0",  # key.pem
    "0068fd0645d8f62f156fa3931e53f1e4ab44a0d8bd58baf124b720cb003c0811",  # test_error_handler.py
    "157d90eb3c284db53c118786762c33adbd07193b6c4de9e04666781618ad49f7",  # Unit_proxy.ml
    "1636d7c0ffa5278e853e29dd39575c9b01705521152f5f81c4123d723b023f98",  # test_executable_lookup.py
    "1d1b42590189a8c191884bfb4188d3c119a284f93fc51079d1fe65c07f3518e8",  # test_runner.ml
    "1e03e651103b3dca1d16eb65f1a5dec704dcac34a8d675b9a6177313ff56b691",  # test_util.py
    "215b23dfabd7eef87b903c2c40369ff7f36d03eaff1b8afbd8f904781f0a3825",  # test_ci.py
    "30abad56de3dbbd8b960e62b7be468e85a048fa9a24d97ab1ef05af18afe4bc3",  # test_util.py
    "6c27b516f46afc8cdb810bd4294e60689a2d7501afbcc9f99961878348874381",  # CHANGELOG.md
    "7a58f30e338394f4a15a0d17f3422bbeac4daa20dab2d5761c3c8a7f0fd98acb",  # test_util.py
    "7ed192504ac751520a434c28c08182ba50341dd1ff9625968d218e44960fb00d",  # test_runner.ml
    "9d12f8f6c8a7d8f62e4294b43ef738c68b7464f3a14872b89ba713180df268cc",  # sample.json
    "9daf05211994478b109908f607674f9251d1fffd401bd19a503df35027c11864",  # README.md
    "a2157d671f46352097ca3bb0af003bd81c36c3ff5f834271442ccdd4e2a184b0",  # test_metric_manager.py
    "ae7c9f95165aff0b836da5283e9c119d1c8d7ad9d169aba95874044b1b03fd55",  # util.py
    "b731b608fe4ffbe32ee642b71e2380c5328b293e5de84502a56ad4dc308ca400",  # test_runner.ml
    "c1e815c8355b93647dcdceb6564f046e2c8698fedb3c368b9cd0cf8beffcef84",  # benchmark.ml
    "d45e3aa608fc7c8241884006983c48a0bc17e4bce63f90219085a0884872369f",  # test_request.ml
    "e816462b7cd0de484c2d6f7a0e60bfdf1dd5dbb8eb067e6b974a5f758b56b316",  # test_metric_manager.py
    "f097378ffe9737eea6a62cb44168e1c6f69bcb32783705a453cb55c3b2a43a55",  # proxy.ml
    "f6d4715205fad77719b831de268260a0df7e827d5f0e0685d2005ee2b98c3e04",  # test_util.py
    "f6f874308e65c849d44bb94766fab22d7fed98d9ca401c52a746a27a400ae08f",  # test_error_handler.py
    "ff1168f1c67356a8044485f59b485fa36d694b9b97a83b4060bb22d437bdf2a3",  # test_clean_project_url.py
}


def _engine_identifier(row: dict[str, Any], history: dict[str, Any]) -> str | None:
    if history != {"count": 177, "sha256": _ENGINE_HISTORY_SHA256} or row.get("Verified") is not False:
        return None
    git = row["SourceMetadata"]["Data"]["Git"]
    if git.get("commit") != _ENGINE_SOURCE_COMMIT:
        return None
    if row["RawSHA256"] in _ENGINE_FIXTURES:
        if row["DetectorName"] in {"Box", "PrivateKey"}:
            return "approved_upstream_fixture_key"
        return "approved_upstream_fixture_input"
    if row["DetectorName"] == "Parsers":  # compiled.sha, 19 tree-sitter documentation digests
        return "approved_nonsecret_document_checksum"
    if git["file"] == "artifacts/semgrep-1.185.0-2c26456ec2d2/core.xz":  # ELF symbol table
        return "approved_nonsecret_compiler_symbol"
    return {
        "1ab12798b9db248eb24afe53cf06f7e74d44179dd9b2dcd68f7a1f38bc6441fc": "approved_nonsecret_document_link_id",
        "033db55e98fb9c90fc15765a8975a552d25a282e2ccf4fc9f57b5d0c9a6f563b": "approved_nonsecret_cli_identifier",
        "18e39120242fd9d7b899d559269a645db4f41412a187a3fce4fa685fdeb9638c": "approved_nonsecret_cli_identifier",
        "0120b90ccf8c43bb364b6577ad5ec0346ccc5544db8c2689b8066b4061f02cd3": "approved_nonsecret_document_link_id",
        "c2a339e1c030c70263cc8c54f45d14a0cb908ee1805adbf992a88d5d5252f971": "approved_nonsecret_receipt_filename",
        # Semgrep 9240f708, spacegrep/perf-data/django-template.po.gz
        # (blob fb4606a0), PLAIN gettext lines 13 and 33940 respectively.
        "bee8f978b1158645e8891295f31d00eba782bca645dd00fa1f3ad0ee5719977e": "approved_nonsecret_gettext_header_name",
        "1c4aff4318ec532e782e5b351185873e5e17d988215d44eb348816dc1c4d73b5": "approved_nonsecret_gettext_format_placeholder",
    }.get(row["RawSHA256"])



# Exact historical resource identifiers reviewed as complete immutable objects.
# Audit 53152584672/1, typed provider inventory and two-object review 896a29e4.
# Never exempt verified findings, other detectors, paths, blobs or unmatched candidate digests.
_V3_RAILWAY_OBJECTS = {
    ('9f62349d8ba5375e031baea4e2ffa3d40aae4000', '70c4b129e3478b1a0de0054b207de9810ffcbf741ad2c08066b795a34a5e4cb3'): ('2650fe9ecf00c18b02534bfac5fa25384e368922', '1be4b91918b5d0e58cba56031abe9b53f8829c59', 'be72c77acf25e1618b87fbad9b2b5dd38fe5efce', '5226b6a336ea4cb3237c74897e3709121dd72010', 13174, 'b1b6c18d7b010c1bdcb9919e58c5115d25f1dff5c4ce20f930f678b98b09268b', 15),
    ('9f62349d8ba5375e031baea4e2ffa3d40aae4000', 'b3ef071da8e6ede8151e460fee14d83658e2494018eb64d87244170641c6eb95'): ('2650fe9ecf00c18b02534bfac5fa25384e368922', 'fe15b03a2aac9ab41adff2eceb61a913b4f31e88', 'be72c77acf25e1618b87fbad9b2b5dd38fe5efce', '5226b6a336ea4cb3237c74897e3709121dd72010', 7586, '8a2b98c8de5524c23a3dcf56db7f7255834a7826b9b53f4c6076971353a12a09', 4),
    ('c62fdf5c723aad5595abe01970016441f3b847e5', '70c4b129e3478b1a0de0054b207de9810ffcbf741ad2c08066b795a34a5e4cb3'): ('0865784729156adc57b3d8b37c80dd7a2298bfa5', '1be4b91918b5d0e58cba56031abe9b53f8829c59', 'be72c77acf25e1618b87fbad9b2b5dd38fe5efce', '5226b6a336ea4cb3237c74897e3709121dd72010', 13174, 'b1b6c18d7b010c1bdcb9919e58c5115d25f1dff5c4ce20f930f678b98b09268b', 3),
    ('c62fdf5c723aad5595abe01970016441f3b847e5', 'b3ef071da8e6ede8151e460fee14d83658e2494018eb64d87244170641c6eb95'): ('0865784729156adc57b3d8b37c80dd7a2298bfa5', 'fe15b03a2aac9ab41adff2eceb61a913b4f31e88', 'be72c77acf25e1618b87fbad9b2b5dd38fe5efce', '5226b6a336ea4cb3237c74897e3709121dd72010', 7586, '8a2b98c8de5524c23a3dcf56db7f7255834a7826b9b53f4c6076971353a12a09', 4),
}

_V3_RAILWAY_UUID = re.compile(rb"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def _v3_railway_approved_rows(root: Path, findings: list[dict[str, Any]], history: dict[str, Any], diagnostics: dict[str, Any] | None = None) -> set[int]:
    """Bind every eligible row to one of the four independently reviewed immutable groups.

    All possible detector-999 UUID candidates in each byte-exact blob were independently
    matched against typed Railway resource metadata. Preserve each original minimum; any added
    observation must independently match the same exact object and candidate digest.
    No credential verification, candidate output, network or generalized path exemption.
    """
    def rejected(reason: str) -> set[int]:
        if diagnostics is not None:
            diagnostics["reason"] = reason
        return set()
    if history != {"count": 177, "sha256": _ENGINE_HISTORY_SHA256}:
        return rejected("history_mismatch")
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REPOSITORY_ID") != "1282576027" or str(root) != "/__w/NICO/NICO" or os.environ.get("GITHUB_WORKSPACE") != str(root):
        return rejected("runtime_scope_mismatch")
    groups: dict[tuple[str, str], list[int]] = {key: [] for key in _V3_RAILWAY_OBJECTS}
    for i, row in enumerate(findings):
        if not _valid_sanitized_trufflehog_finding(row):
            return rejected("sanitized_row_invalid")
        git = row["SourceMetadata"]["Data"]["Git"]
        commit, path = git.get("commit"), git.get("file")
        if type(commit) is not str or type(path) is not str:
            continue
        if row.get("DetectorType") != 999 or row.get("DetectorName") != "RailwayApp" or row.get("Verified") is not False:
            continue
        key = (commit, hashlib.sha256(b"nico-path-v1\0" + path.encode("utf-8")).hexdigest())
        if key in groups:
            groups[key].append(i)
    counts = [len(groups[key]) for key in _V3_RAILWAY_OBJECTS]
    minima = [scope[-1] for scope in _V3_RAILWAY_OBJECTS.values()]
    if diagnostics is not None:
        diagnostics.update({"observed_group_counts": counts, "reviewed_group_minima": minima,
                            "total_sanitized_rows": len(findings)})
    if any(actual < minimum for actual, minimum in zip(counts, minima)) or sum(counts) > 64:
        return rejected("group_count_mismatch")
    def git_bytes(*args: str, limit: int = 8_388_608) -> bytes:
        env = dict(PATH="/usr/bin:/bin", HOME="/nonexistent", LC_ALL="C", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
        result = subprocess.run(["/usr/bin/git", "-c", "safe.directory=/__w/NICO/NICO", "--no-replace-objects", *args], cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=8)
        if len(result.stdout) > limit:
            raise ValueError("historical_object_output_too_large")
        return result.stdout
    def tree_matches(tree: str, path_hash: str) -> list[bytes]:
        raw = git_bytes("ls-tree", "-r", "-z", "--full-tree", tree)
        if raw and not raw.endswith(b"\0"):
            raise ValueError("historical_tree_invalid")
        hit = []
        for entry in raw.split(b"\0"):
            if not entry:
                continue
            meta, sep, path = entry.partition(b"\t")
            if not sep:
                raise ValueError("historical_tree_entry_invalid")
            if hashlib.sha256(b"nico-path-v1\0" + path).hexdigest() == path_hash:
                hit.append(meta)
        return hit
    candidate_digests: dict[str, set[str]] = {}
    approved: set[int] = set()
    try:
        if git_bytes("rev-parse", "--is-shallow-repository", limit=16) != b"false\n":
            return rejected("shallow_checkout")
        head = os.environ.get("GITHUB_SHA", "")
        if re.fullmatch(r"[a-f0-9]{40}", head) is None or git_bytes("rev-parse", "HEAD", limit=64) != (head + "\n").encode("ascii"):
            return rejected("head_mismatch")
        for (commit, path_hash), (tree, blob, parent, prior, size, sha256, _) in _V3_RAILWAY_OBJECTS.items():
            if git_bytes("rev-parse", commit + "^{tree}", limit=64) != (tree + "\n").encode("ascii"):
                return rejected("commit_tree_mismatch")
            if git_bytes("rev-list", "--parents", "-n", "1", commit, limit=128).split() != [commit.encode("ascii"), parent.encode("ascii")]:
                return rejected("parent_mismatch")
            if git_bytes("rev-parse", parent + "^{tree}", limit=64) != (prior + "\n").encode("ascii"):
                return rejected("prior_tree_mismatch")
            hits = tree_matches(tree, path_hash)
            if len(hits) != 1 or hits[0] not in {b"100644 blob " + blob.encode("ascii"), b"100755 blob " + blob.encode("ascii")} or tree_matches(prior, path_hash):
                return rejected("path_or_blob_mismatch")
            if blob not in candidate_digests:
                # Only these two immutable source objects were reviewed. Verify bytes before deriving hashes.
                raw = git_bytes("cat-file", "blob", blob, limit=size)
                if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha256 or hashlib.sha1(b"blob " + str(size).encode("ascii") + b"\0" + raw).hexdigest() != blob:
                    return rejected("blob_bytes_mismatch")
                matches = _V3_RAILWAY_UUID.findall(raw)
                digests = {hashlib.sha256(item).hexdigest() for item in matches}
                if len(matches) != 4 or len(digests) != 4:
                    return rejected("uuid_set_mismatch")
                candidate_digests[blob] = digests
            for i in groups[(commit, path_hash)]:
                row = findings[i]
                line = row["SourceMetadata"]["Data"]["Git"].get("line")
                if type(line) is not int or line <= 0 or row.get("RawSHA256") not in candidate_digests[blob]:
                    return rejected("candidate_row_mismatch")
                approved.add(i)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, subprocess.SubprocessError):
        return rejected("git_or_data_error")
    if len(approved) != sum(counts):
        return rejected("exact_membership_mismatch")
    if diagnostics is not None:
        diagnostics.update({"reason": "exact_object_membership_passed", "approved_rows": len(approved)})
    return approved


def _trufflehog(root: Path, *, require_sanitized: bool = False,
                locations: list[tuple] | None = None,
                blocking_commits: list[object] | None = None,
                resource_diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    findings, error = _read_json_lines(root, "trufflehog.json")
    summary, summary_error = _read_json(root, "trufflehog-summary.json")
    sanitized_rows = isinstance(findings, list) and any("SanitizationSchema" in finding for finding in findings)
    capture_claimed = isinstance(summary, dict) and "schema" in summary
    if require_sanitized or capture_claimed or sanitized_rows:
        if not _valid_sanitized_trufflehog_capture(root, findings, summary):
            return _record(root, "trufflehog.json", "unavailable", len(findings or []),
                           reason="invalid_sanitized_capture", capture_complete=False)
    if (
        error
        or findings is None
        or summary_error
        or not isinstance(summary, dict)
        or str(summary.get("status") or "") != "completed"
    ):
        return _record(
            root,
            "trufflehog.json",
            "unavailable",
            len(findings or []),
            reason=error or summary_error or "unexpected_json_shape",
            capture_complete=False,
        )

    blocking = 0
    needs_review = 0
    approved_test_placeholders = 0
    approved_nonsecret_identifiers = 0
    # Railway metadata identifies this one prior production deployment (f1731f9c).
    # Require the sanitized detector record, including its original Git location.
    deployment = {
        "SanitizationSchema": "nico.security-audit.trufflehog.finding.v1",
        "DetectorName": "RailwayApp", "DetectorType": 999, "Verified": False,
        "RawSHA256": "cd82eb24191cc20089af864fdd10f84771cf216a0b22afd9c8ab9158f6926093",
        "SourceMetadata": {"Data": {"Git": {
            "commit": "b8060b4532aad6ddbe292ef0e418178be5fe6fb0",
            "file": "docs/ordinary_architecture_candidate/live-acceptance.md", "line": 3,
        }}},
    }
    history = _engine_history(findings) if sanitized_rows else {}
    unique_deployment = sanitized_rows and findings.count(deployment) == 1
    historical_keys = [_historical_gitlab_nonsecret(row) for row in findings]
    historical_counts = {key: historical_keys.count(key) for key in _HISTORICAL_GITLAB_NONSECRET}
    triage: list[dict[str, Any]] = []
    v3_reviewed_rows = _v3_railway_approved_rows(root, findings, history, resource_diagnostics) if sanitized_rows else set()
    for ordinal, (finding, historical_key) in enumerate(zip(findings, historical_keys), 1):
        path = _trufflehog_source_path(finding)
        verified = finding.get("Verified") is True
        fixture_path = path.startswith("tests/") or path == ".env.example"
        if verified:
            disposition = "blocking_verified_secret"
            blocking += 1
        elif (
            path == "docs/operator-report-approval.md"
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            in {
                "baad0101f41fbbf2c15da26fee7ec21b0b5a069aa0763ffd267a155607a77b16",
                "583d7cd14d26cb9df88cbd31b72a31873c25f050af9988d8190617889d46f9cb",
            }
        ):
            # PR #1589 evidence: Railway deployment metadata confirms this exact
            # UUID is the deployment ID for 906daf8, not an authentication token.
            # PR #1592: fresh Railway metadata likewise confirms the second
            # digest is the successful f549dd2 production deployment identifier.
            # Retain the finding; never exempt verified values or other UUIDs.
            disposition = "approved_nonsecret_deployment_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "docs/human-report-repair-acceptance.md"
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            == "c0bf88741ce6e66e63e896c5ceb8e4e882ed2049facd3a88cc1d6826cd6dd2e9"
        ):
            # PR #1593: owner authorized this exact disposition after fresh
            # Railway metadata confirmed the successful 7fde559 deployment ID.
            # Verified findings still block above; retain this finding as evidence.
            disposition = "approved_nonsecret_deployment_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "NICO-Ship-Checkpoint.md"
            and finding.get("Verified") is False
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            == "74578dc40d97154cfd69c5767cb023643eba010802aba8dc329306074433c3c8"
        ):
            # PR #1618: authenticated Railway deployment metadata and the exact
            # retained scanner artifact identify this value as the successful
            # 59dfa4d deployment ID, not a credential. Retain the observation;
            # other values, paths, detectors and all verified secrets still block.
            disposition = "approved_nonsecret_deployment_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "NICO-Ship-Checkpoint.md"
            and finding.get("Verified") is False
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            == "0ca2174e3995d9ab44fc39f79cace1ebe0ee83e6a2d55ed1ece16ebcee500a21"
        ):
            # PR #1620: authenticated Railway project metadata and retained
            # CI artifact 10583914606 establish this exact nonsecret project ID.
            # Preserve the observation; verified values and other paths block.
            disposition = "approved_nonsecret_project_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "NICO-Ship-Checkpoint.md"
            and finding.get("Verified") is False
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            == "ab15a06f193e60201aa9e3bf61638905457c681a70fcce1083d13c6c2e9a49d9"
        ):
            # PR #1620: connector response identifies this exact value as its
            # read-only discovery conversation ID (CI artifact 10584863453).
            # No credential exemption extends to other values or verified hits.
            disposition = "approved_nonsecret_thread_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "NICO-Ship-Checkpoint.md"
            and finding.get("Verified") is False
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            in {
                "c8c06a22b8d59fc397706d825d2a827cfed0aa2a96b77375bfac5fc2e9aeebdc",
                "20ac6fd29475931e12bf0ed0699f2bb90b015473b06b0ee851d7ea66c22d9106",
                "38d4c5aa49b3148fd4733253d6c9f9a26b7cceea4b6094c9f40f452901c694c2",
                "759a908e7712d7e3fde18658d8a8b87010c0982dfd3928128b5649bf6dc5928b",
                "1e54f8132a238ed92b61943930014e12096ab783906227a47c490c90bdb888f9",
                "06f64a07f6c593ff3a046b7c11c0f2cfe6d7a0dde3772495a8305dce9c765a01",
                "946d01d249e1722b696f5b5c41e4516a659221a79d0ea9eb037d83e7722ed610",
                "6d4640b92e987e8f4f2165f9aeff775cff9de58ffcc1f7f43d5e95035ca04395",
                "2b28038ac24e811f5f664df493ecd9296b09c7917b51a54974bcb5cbcfb5ddce",
                "6fca1bec657f5f87061bb05e4f689a3f669c66ddd8d93f1bdb90da530db2e452",
                "ef9eb96c9686e4314a4a0dfed94e8c026ca73e7e350895ac129ce57164da3d10",
                "ab6604b5617b61f4670629e75f542f1d93c433174affb467e76d73a5eda1d642",
                "1980b2f6dab7776d10baa4343cca6b20d8af6aaec1a99137932989a3a81fff37",
            }
        ):
            # Artifact10589039830 and authenticated Railway deployment metadata
            # identify this exact value as a prior successful deployment ID.
            # Retain the hit; other values and all verified secrets still block.
            # Artifact10593284621 plus Railway deployment metadata establish
            # the second exact digest as the serving 16ea1be deployment ID.
            # PR1628 artifact10605665271 and native Railway metadata establish
            # the final two digests as exact deployment IDs for source2f340194.
            # PR1629 artifact10606379512 and native Railway metadata establish
            # the fifth digest as the serving c5748f4 deployment ID, not a token.
            # PR1630 artifact10609745470 and native Railway metadata establish
            # the sixth digest as the serving 3d43c7a deployment ID, not a token.
            # PR1627 artifact10612373526 and native Railway metadata establish
            # the two added digests as current/replaced 34ddac28 deployment IDs.
            # PR1627 artifact10670704430 and native Railway metadata establish
            # the last digest as the SUCCESS d5b3de33 serving deployment ID.
            # Artifact10697678746 and native Railway metadata establish the
            # added digest as the SUCCESS 065baca8 serving deployment ID.
            # PR1641 artifact10717384136 and authenticated Railway metadata
            # identify the added digest as the replaced initial d5b3de33 deployment.
            # Its REMOVED status does not make the deployment ID a credential.
            # PR1641 artifact10780830520 and authenticated Railway metadata
            # identify the final digest as the SUCCESS faaa10b0 deployment ID.
            # PR1644 artifact10864619748 and authenticated Railway metadata
            # identify the added digest as the SUCCESS 31269344 deployment ID.
            # Preserve the exact path/detector/Verified-is-False guards above.
            disposition = "approved_nonsecret_deployment_identifier"
            approved_nonsecret_identifiers += 1
        elif (
            path == "NICO-Ship-Checkpoint.md"
            and finding.get("Verified") is False
            and finding.get("DetectorName") == "RailwayApp"
            and _trufflehog_raw_digest(finding)
            == "55a16aefae99e52dade482f9cecc291d6b5b5a97a92910132fcaa43f9ec8e6c5"
        ):
            # Artifact10593284621 and authenticated Railway service metadata
            # identify this exact value as the NICO service ID, not a token.
            disposition = "approved_nonsecret_service_identifier"
            approved_nonsecret_identifiers += 1
        elif identifier := _engine_identifier(finding, history):
            disposition = identifier
            if disposition.startswith("approved_upstream_fixture_"):
                approved_test_placeholders += 1
            else:
                approved_nonsecret_identifiers += 1
        elif historical_key is not None and historical_counts[historical_key] == 1:
            disposition = _HISTORICAL_GITLAB_NONSECRET[historical_key][1]
            approved_nonsecret_identifiers += 1
        elif unique_deployment and finding == deployment:
            disposition = "approved_nonsecret_deployment_identifier"
            approved_nonsecret_identifiers += 1
        elif _approved_review_pdf_service_occurrence(finding):
            # Retain the observation; approval covers only these exact occurrences.
            disposition = "approved_nonsecret_service_identifier"
            approved_nonsecret_identifiers += 1
        elif ordinal - 1 in v3_reviewed_rows:
            disposition = "approved_nonsecret_exact_historical_railway_resource_identifier"
            approved_nonsecret_identifiers += 1
        elif fixture_path:
            disposition = "approved_unverified_test_placeholder"
            approved_test_placeholders += 1
        else:
            disposition = "blocking_unverified_non_fixture"
            blocking += 1
        if locations is not None and blocking <= 64 and disposition.startswith("blocking_"):
            git = finding["SourceMetadata"]["Data"]["Git"]
            locations.append((ordinal, git.get("commit"), git.get("file"),
                              finding.get("DetectorType"), finding["Verified"], disposition))
        if blocking_commits is not None and len(blocking_commits) < 5 and disposition.startswith("blocking_"):
            blocking_commits.append(finding["SourceMetadata"]["Data"]["Git"].get("commit"))
        triage.append(
            {
                "file": path,
                "detector": str(finding.get("DetectorName") or "unknown"),
                "verified": verified,
                "disposition": disposition,
            }
        )
    return _record(
        root,
        "trufflehog.json",
        "completed",
        len(findings),
        blocking=blocking,
        needs_review=needs_review,
        approved_test_placeholders=approved_test_placeholders,
        approved_nonsecret_identifiers=approved_nonsecret_identifiers,
        triage=triage[:200],
        **({"engine_history": history} if history else {}),
        summary_artifact_hash=_digest(root, "trufflehog-summary.json"),
    )


def _eslint(root: Path) -> dict[str, Any]:
    summary, error = _read_json(root, "eslint-summary.json")
    if error or not isinstance(summary, dict):
        return _record(root, "eslint-summary.json", "unavailable", 0, reason=error or "unexpected_json_shape")
    return _record(
        root,
        "eslint-summary.json",
        str(summary.get("status") or "unavailable"),
        int(summary.get("finding_count") or 0),
        error_count=int(summary.get("error_count") or 0),
        warning_count=int(summary.get("warning_count") or 0),
        configured=bool(summary.get("configured")),
    )


def _credential_scan(root: Path) -> dict[str, Any]:
    data, error = _read_json(root, "credential-scan.json")
    findings = data.get("findings") if isinstance(data, dict) else None
    if error or not isinstance(findings, list):
        return _record(root, "credential-scan.json", "unavailable", 0, reason=error or "unexpected_json_shape")
    return _record(root, "credential-scan.json", "completed", len(findings))


def evaluate_gate(tools: dict[str, dict[str, Any]], *, root: Path | None = None) -> list[str]:
    blockers: list[str] = []
    for name in sorted(REQUIRED_TOOLS):
        status = str((tools.get(name) or {}).get("status") or "unavailable")
        if status not in {"completed", "completed_clean"}:
            blockers.append(f"required scanner {name} status is {status}")

    pip_findings = int((tools.get("pip-audit") or {}).get("finding_count") or 0)
    npm_findings = int((tools.get("npm-audit") or {}).get("finding_count") or 0)
    if root is not None and ((root / "pip-audit-runtime.json").exists()
                             or _digest(root, "requirements.txt") == _BACKPORT_REQUIREMENTS):
        raw, error = _read_json(root, "pip-audit.json")
        review = _pillow_backport(root, raw.get("dependencies", []) if isinstance(raw, dict) else [])
        tools["pip-audit"]["backport"] = review
        if not error and pip_findings == 1 and review["status"] == "qualified":
            pip_findings -= 1  # Only the adjudicated instance. Raw scanner count stays intact.
        else:
            blockers.append("Pillow runtime backport lacks exact qualification")
    if pip_findings:
        blockers.append(f"pip-audit reported {pip_findings} known vulnerabilities")
    if npm_findings:
        blockers.append(f"npm audit reported {npm_findings} known production vulnerabilities")

    credential_findings = int((tools.get("credential-scan") or {}).get("finding_count") or 0)
    if credential_findings:
        blockers.append(f"credential-scan reported {credential_findings} high-confidence secrets")

    for name in ("gitleaks", "trufflehog"):
        count = int((tools.get(name) or {}).get("blocking") or 0)
        if count:
            blockers.append(f"{name} reported {count} unapproved potential secrets")

    bandit_blocking = int((tools.get("bandit") or {}).get("blocking") or 0)
    if bandit_blocking:
        blockers.append(f"Bandit reported {bandit_blocking} high/critical findings")

    semgrep_blocking = int((tools.get("semgrep") or {}).get("blocking") or 0)
    if semgrep_blocking:
        blockers.append(f"Semgrep reported {semgrep_blocking} high-confidence blocking findings")

    typescript_findings = int((tools.get("typescript") or {}).get("finding_count") or 0)
    if typescript_findings:
        blockers.append(f"TypeScript reported {typescript_findings} errors")

    eslint = tools.get("eslint") or {}
    if eslint.get("configured") and int(eslint.get("error_count") or 0):
        blockers.append(f"ESLint reported {int(eslint.get('error_count') or 0)} errors")
    return blockers


def evaluate_review_required(tools: dict[str, dict[str, Any]]) -> list[str]:
    review: list[str] = []
    semgrep = tools.get("semgrep") or {}
    if semgrep.get("capture_complete") is False:
        review.append(
            f"semgrep retained {int(semgrep.get('diagnostic_count') or 0)} analyzer diagnostics; partial capture requires review"
        )
    for name in ("bandit", "semgrep", "osv-scanner", "gitleaks", "trufflehog"):
        tool = tools.get(name) or {}
        count = int(tool.get("needs_review") or 0)
        if name == "osv-scanner":
            count = int(tool.get("finding_count") or 0)
        if count:
            review.append(f"{name} retained {count} non-blocking findings for human review")
    for name in ("bandit", "gitleaks", "trufflehog"):
        tool = tools.get(name) or {}
        candidates = int(
            tool.get("candidate_false_positive")
            or tool.get("approved_test_placeholders")
            or 0
        )
        if candidates:
            review.append(f"{name} retained {candidates} triaged candidates with evidence")
    return review


def build_manifest(root: Path, *, repository: str = "", run_id: str = "",
                   require_sanitized_trufflehog: bool = False,
                   locations: list[tuple] | None = None,
                   trufflehog_blocking_commits: list[object] | None = None,
                   resource_diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    tools = {
        "pip-audit": _pip_audit(root),
        "npm-audit": _npm_audit(root),
        "bandit": _bandit(root),
        "semgrep": _semgrep(root),
        "osv-scanner": _osv(root),
        "gitleaks": _gitleaks(root),
        "trufflehog": _trufflehog(root, require_sanitized=require_sanitized_trufflehog,
                                 locations=locations if require_sanitized_trufflehog else None,
                                 blocking_commits=trufflehog_blocking_commits if require_sanitized_trufflehog else None,
                                 resource_diagnostics=resource_diagnostics if require_sanitized_trufflehog else None),
        "typescript": _summary_tool(root, "typescript-summary.json"),
        "eslint": _eslint(root),
        "credential-scan": _credential_scan(root),
    }
    blockers = evaluate_gate(tools, root=root)
    review_required = evaluate_review_required(tools)
    generated_at = (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    return {
        "artifact_schema": VERSION,
        "worker_execution_state": "failed" if blockers else "completed",
        "repository": repository,
        "run_id": run_id,
        "trufflehog_capture_contract": "sanitized_v1" if require_sanitized_trufflehog else "legacy_offline_compatible",
        "generated_at": generated_at,
        "tools": tools,
        "partial_capture_tools": sorted(
            name for name, record in tools.items() if record.get("capture_complete") is False
        ),
        "security_gate": {
            "scope": "blocking_risk_policy",
            "status": "blocked" if blockers else "passed",
            "blockers": blockers,
            "review_required": review_required,
            "known_production_dependency_vulnerabilities_allowed": False,
            "missing_required_scanners_allowed": False,
            "untriaged_secret_findings_allowed": False,
            "high_confidence_workflow_injection_allowed": False,
        },
        "human_review_required": True,
        "client_delivery_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and enforce NICO security audit evidence")
    parser.add_argument("--root", default=".")
    parser.add_argument("--output", default="scanner-worker-artifact.json")
    parser.add_argument("--gate-output", default="security-gate.json")
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--require-sanitized-trufflehog", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    commits = [] if args.enforce and args.require_sanitized_trufflehog and os.getenv("GITHUB_EVENT_NAME") == "pull_request" else None
    locations = [] if args.enforce and args.require_sanitized_trufflehog and os.getenv("NICO_CAPTURE_SCOPE") else None
    resource_diagnostics: dict[str, Any] = {}
    manifest = build_manifest(
        root,
        repository=os.getenv("GITHUB_REPOSITORY", ""),
        run_id=os.getenv("GITHUB_RUN_ID", ""),
        require_sanitized_trufflehog=args.require_sanitized_trufflehog,
        locations=locations,
        trufflehog_blocking_commits=commits,
        resource_diagnostics=resource_diagnostics if args.enforce else None,
    )
    (root / args.output).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    gate = manifest["security_gate"]
    (root / args.gate_output).write_text(
        json.dumps(gate, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(gate, sort_keys=True))
    if args.enforce and (history := manifest["tools"]["trufflehog"].get("engine_history")):
        print(json.dumps({"trufflehog_engine_history": history}, sort_keys=True))
    if args.enforce and args.require_sanitized_trufflehog:
        print(json.dumps({"historical_resource_membership": resource_diagnostics}, sort_keys=True))
    if locations and gate["blockers"]:
        try:
            if __package__:
                from .audit_rejection_envelope import seal
            else:
                from audit_rejection_envelope import seal
            tool = manifest["tools"]["trufflehog"]
            if tool.get("engine_history") != {"count": 177, "sha256": _ENGINE_HISTORY_SHA256}:
                raise ValueError
            if (os.environ["NICO_REJECTION_SCOPE"] != "true"
                    or gate["blockers"] != [f"trufflehog reported {len(locations)} unapproved potential secrets"]):
                raise ValueError
            ciphertext = seal(tool, locations).encode("ascii")
            if len(ciphertext) > 48000 or not re.fullmatch(rb"[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+){4}", ciphertext):
                raise ValueError
            # No workspace file or log transport. Publish readiness only after close.
            folder = Path(os.environ["RUNNER_TEMP"]) / "nico-provenance-v3"
            folder.mkdir(mode=0o700)
            fd = os.open(folder / "receipt.jwe", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as out:
                if out.write(ciphertext) != len(ciphertext):
                    raise ValueError
            import hashlib as envelope_hash
            print("NICO_PROVENANCE_V3", os.environ["NICO_CAPTURE_SCOPE"],
                  tool["summary_artifact_hash"], envelope_hash.sha256(ciphertext).hexdigest(),
                  "release=false")
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as output:
                output.write("rejection_ready=true\n")
        except Exception:
            print("NICO_PROVENANCE_V3 withheld")
    if commits:
        print(json.dumps(_blocked_trufflehog_history(root, commits), sort_keys=True))
    return 1 if args.enforce and gate["blockers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
