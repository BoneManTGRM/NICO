"""Verify the private remediation captures and emit a bounded observation receipt."""
import json
import os
from pathlib import Path

from nico.ci_audit_receipt import component, workflow_identity

SCANS = {
    "osv": ("osv.json", {0, 1}), "pip-audit": ("pip-audit.json", {0, 1}),
    "npm-audit": ("npm-audit.json", {0, 1}), "bandit": ("bandit.json", {0, 1}),
    "semgrep": ("semgrep.json", {0, 1}), "gitleaks": ("gitleaks.json", {0, 1}),
    "trufflehog": ("trufflehog.jsonl", {0, 183}), "typescript": ("typescript.log", {0}),
}
COUNTS = ("dependency_material", "dependency_review", "osv_grouped_records", "bandit_material",
          "semgrep_material", "secret_history_material", "secret_history_test_only")


def _parse_reason_codes(warnings, static_capture):
    # Scanner messages, including malformed ones, stay inside the job. Return
    # only constant vocabulary, never scanner text, rule IDs, paths, or counts.
    if not isinstance(warnings, list):
        return ["warning-shape"]
    reasons = set()
    for warning in warnings:
        text = warning.lower() if isinstance(warning, str) else ""
        if text.startswith(("gitleaks ", "trufflehog ", "some trufflehog ")):
            reasons.add("gitleaks-parse" if text.startswith("gitleaks ") else "trufflehog-parse")
        elif text.startswith(("bandit ", "semgrep ")):
            tool = "bandit" if text.startswith("bandit ") else "semgrep"
            if "timeout" in text:
                reasons.add(tool + "-timeout")
            if "analyzer diagnostics" in text:
                reasons.add(tool + "-diagnostics")
            if "timeout" not in text and "analyzer diagnostics" not in text:
                reasons.add(tool + "-parse")
        elif warning == "Static analyzer output could not be parsed as JSON.":
            sources = [name for name in ("bandit", "semgrep")
                       if isinstance(static_capture, dict) and isinstance(static_capture.get(name), dict)
                       and static_capture[name].get("completed") is False]
            reasons.update(name + "-incomplete" for name in sources)
            reasons.add("static-json")
        else:
            reasons.add("other-parse")
    return sorted(reasons)


def build(root, identity):
    manifest_file = root / "remediation-manifest.json"
    text = manifest_file.read_text()
    manifest = json.loads(text)
    complexity_file = root / "complexity-manifest.json"
    complexity = json.loads(complexity_file.read_text())
    warnings = manifest["parse_warnings"]
    # A successful zero-finding TruffleHog process writes a present, zero-byte JSONL file.
    empty_history = root / "trufflehog.jsonl"
    if (warnings == ["TruffleHog output missing."] and empty_history.is_file() and empty_history.stat().st_size == 0
            and (root / "trufflehog.exit").read_text().strip() == "0"):
        warnings = []
    blocked = ("raw_secret", "secret_value", "private_key_value", "authorization: bearer")
    reasons = []
    if manifest.get("artifact_schema") != "nico.remediation_manifest.v2":
        reasons.append("manifest-schema")
    if any(key in text.lower() for key in blocked):
        reasons.append("redaction-boundary")
    if complexity.get("status") != "attached":
        reasons.append("complexity-not-attached")
    reasons.extend(_parse_reason_codes(warnings, manifest.get("static_capture")))
    if reasons:
        raise ValueError("remediation evidence rejected: " + ",".join(reasons))
    if (manifest["summary"]["typescript_completed"] is not True
            or manifest["summary"]["static_capture_complete"] is not True
            or set(manifest["dependencies"]["scanner_completion"]) != {"osv", "pip_audit", "npm_audit"}
            or not all(v is True for v in manifest["dependencies"]["scanner_completion"].values())):
        raise ValueError("required remediation scanners were incomplete")
    captures = {}
    for name, (filename, completed_codes) in SCANS.items():
        path = root / filename
        code = int((root / (name + ".exit")).read_text().strip())
        data = component(path, allow_empty=name in {"trufflehog", "typescript"})
        if code not in completed_codes or data["sha256"] != manifest["input_sha256"][name]:
            raise ValueError("remediation input digest or scanner exit status failed verification")
        captures[name] = dict(data, exit_code=code)
    for name, field in (("osv", "results"), ("pip-audit", "dependencies"), ("bandit", "results"), ("semgrep", "results")):
        if not isinstance(json.loads((root / SCANS[name][0]).read_bytes()).get(field), list):
            raise ValueError("invalid remediation scanner result")
    if type(json.loads((root / "npm-audit.json").read_bytes())["metadata"]["vulnerabilities"]["total"]) is not int:
        raise ValueError("invalid npm audit result")
    counts = {name: manifest["summary"][name] for name in COUNTS}
    if any(type(n) is not int or not 0 <= n <= 10_000_000 for n in counts.values()):
        raise ValueError("invalid remediation summary count")
    return {"schema": "nico.remediation_receipt.v1", "identity": identity, "captures": captures,
            "remediation_manifest": component(manifest_file), "complexity_manifest": component(complexity_file),
            "counts": counts, "human_review_required": True, "client_delivery_allowed": False}


if __name__ == "__main__":
    identity = workflow_identity(os.environ["GITHUB_SHA"])
    receipt = build(Path("remediation-evidence"), identity)
    Path("remediation-receipt.json").write_text(json.dumps(receipt, sort_keys=True) + "\n")
