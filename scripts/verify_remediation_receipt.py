"""Verify the private remediation captures and emit a bounded observation receipt."""
import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from nico.ci_audit_receipt import component, workflow_identity
from scripts.build_remediation_manifest import staged_semgrep_capture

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


def build(root, identity, *, staged_semgrep=None, staged_semgrep_sha256=None, repo=None):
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
    reported_semgrep = manifest["static_capture"]["semgrep"]
    if staged_semgrep is not None:
        semgrep_rows, capture, index = staged_semgrep_capture(
            staged_semgrep, repo or Path.cwd(), staged_semgrep_sha256
        )
        header = json.loads((staged_semgrep / "manifest.json").read_bytes())
        bindings = {"commit": "commit", "tree": "tree", "github_sha": "commit",
                    "run_id": "run_id", "run_attempt": "attempt", "repository": "repository"}
        if any(header.get(key) != identity.get(field) for key, field in bindings.items()):
            raise ValueError("staged Semgrep receipt identity mismatch")
        material_rows = [item for item in manifest["static"] if item["tool"] == "semgrep"]
        if (json.dumps(reported_semgrep, sort_keys=True) != json.dumps(capture, sort_keys=True)
                or manifest["input_sha256"].get("semgrep") != capture["evidence_sha256"]
                or manifest["summary"]["semgrep_material"] != capture["material_count"]
                or json.dumps(material_rows, sort_keys=True) != json.dumps(semgrep_rows, sort_keys=True)):
            raise ValueError("staged Semgrep manifest does not match verified evidence")
        # The public component describes the canonical private capture inventory.
        # Original stages and their exit codes have been independently validated.
        captures["semgrep"] = {"bytes": index["bytes"], "sha256": index["sha256"], "exit_code": 0}
    elif (staged_semgrep_sha256 is not None or "mode" in reported_semgrep
          or "NICO_SEMGREP_CAPTURE_SHA256" in os.environ):
        raise ValueError("staged Semgrep evidence and its commitment are required")
    for name, (filename, completed_codes) in SCANS.items():
        if name == "semgrep" and staged_semgrep is not None:
            continue
        path = root / filename
        code = int((root / (name + ".exit")).read_text().strip())
        data = component(path, allow_empty=name in {"trufflehog", "typescript"})
        if code not in completed_codes or data["sha256"] != manifest["input_sha256"][name]:
            raise ValueError("remediation input digest or scanner exit status failed verification")
        captures[name] = dict(data, exit_code=code)
    for name, field in (("osv", "results"), ("pip-audit", "dependencies"), ("bandit", "results"), ("semgrep", "results")):
        if name == "semgrep" and staged_semgrep is not None:
            continue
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged-semgrep", type=Path)
    parser.add_argument("--staged-semgrep-sha256")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    output = Path("remediation-receipt.json")
    staged = (args.staged_semgrep is not None or args.staged_semgrep_sha256 is not None
              or "NICO_SEMGREP_CAPTURE_SHA256" in os.environ)
    try:
        if staged:
            output.unlink(missing_ok=True)
        identity = workflow_identity(os.environ["GITHUB_SHA"], repo=args.repo if staged else None)
        receipt = build(Path("remediation-evidence"), identity, staged_semgrep=args.staged_semgrep,
                        staged_semgrep_sha256=args.staged_semgrep_sha256, repo=args.repo)
        encoded = json.dumps(receipt, sort_keys=True) + "\n"
        if staged:
            tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False)
            try:
                with tmp:
                    tmp.write(encoded)
                Path(tmp.name).replace(output)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        else:
            output.write_text(encoded)
    except Exception:
        if staged:
            raise SystemExit("staged remediation evidence rejected") from None
        raise
