"""Exercise the production private binder and independent immutable receipt check using the existing owned fixture."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from pypdf import PdfReader
import pytest
import yaml

from scripts import phase1_closure_receipt as closure
from scripts.comprehensive_production_run_handoff_v1 import canonical_json_sha256
from tests.test_phase1_completion_report_binder_v1 import _write_source_pdf, evidence

ROOT = Path(__file__).resolve().parents[1]
SHA, ASSESSED, RUN, ATTEMPT = "3" * 40, "9" * 40, 301, 2
REPOSITORY = "example/closure-test"
START, END = "2026-01-01T01:00:00Z", "2026-01-01T01:04:00Z"
JOB_STEPS = ["Require passing live evidence contract", "Upload validated production acceptance receipt",
             "Publish successful production acceptance status", closure.PRIVATE_STEP]


def completed_run():
    run = dict(id=RUN, run_attempt=ATTEMPT, head_sha=SHA, head_branch="main", name="Unified Production Acceptance",
               event="workflow_run", path=".github/workflows/two-service-production-acceptance.yml",
               status="completed", conclusion="success", updated_at=END)
    steps = [dict(name=name, number=i+1, status="completed", conclusion="success", completed_at=START)
             for i, name in enumerate(JOB_STEPS)]
    job = dict(id=81, run_id=RUN, run_attempt=ATTEMPT, head_sha=SHA, status="completed", conclusion="success",
               completed_at=END, name=closure.LIVE_JOB, steps=steps)
    return run, {"jobs": [job]}


@pytest.mark.parametrize("change", ["run", "attempt", "sha", "path", "failure", "job_attempt", "skipped", "late"])
def test_source_attempt_must_complete_all_steps(change):
    run, jobs = completed_run()
    job = jobs["jobs"][0]
    if change in ("run", "attempt", "sha", "path", "failure"):
        key, val = {"run": ("id", RUN+1), "attempt": ("run_attempt", ATTEMPT+1), "sha": ("head_sha", ASSESSED),
                    "path": ("path", "a.yml"), "failure": ("conclusion", "failure")}[change]
        run[key] = val
    elif change == "job_attempt":
        job["run_attempt"] += 1
    elif change == "skipped":
        job["steps"][-2]["conclusion"] = "skipped"
    else:
        job["completed_at"] = "2026-01-01T01:05:00Z"
    with pytest.raises(ValueError):
        closure.verify_attempt(run, jobs, SHA, RUN, ATTEMPT)


def zip_record(identifier, name, member, payload):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as zipfile:
        zipfile.writestr(member, closure.encoded_receipt(payload))
    data = buffer.getvalue()
    return {"name": name, "id": identifier, "digest": "sha256:" + sha256(data).hexdigest(), "size_in_bytes": len(data),
            "expired": False, "workflow_run": {"id": RUN, "head_sha": SHA}}, data


def test_private_binding_to_verified_public_receipt(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for entry in ("scripts", "nico", "docs"):
        (tmp_path / entry).symlink_to(ROOT / entry)
    interpreter = tmp_path / "nico-private-closure-python/bin/python"
    interpreter.parent.mkdir(parents=True)
    interpreter.symlink_to(sys.executable)
    env = {"GITHUB_REPOSITORY": REPOSITORY, "RELEASE_SHA": SHA, "SOURCE_RUN_ID": str(RUN),
           "SOURCE_RUN_ATTEMPT": str(ATTEMPT), "NICO_PRODUCTION_BACKEND_STATUS_CONTEXT": "successful-cat - NICO",
           "GITHUB_RUN_ID": str(RUN), "GITHUB_RUN_ATTEMPT": str(ATTEMPT),
           "GITHUB_OUTPUT": str(tmp_path / "step-output"), "RUNNER_TEMP": str(tmp_path), "GITHUB_ACTION": "owned-fixture"}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    private = Path("audit-results/two-service-live-artifacts")
    private.mkdir(parents=True)
    original = private / "pass-2-comprehensive.pdf"
    _write_source_pdf(original, ASSESSED)
    metadata = {"authorized_scope": "example/repo — Read-only assessment.",
                "access_method": "Public GitHub repository via HTTPS/API — read-only access"}
    assessment = "comprun_" + "1" * 32
    canonical = {"identity": {"run_id": assessment, "repository": "example/repo", "commit_sha": ASSESSED, **metadata}, "engagement_metadata": metadata}
    closure.write_json(private / "pass-2-comprehensive.json", canonical)
    acceptance, audit, release, _ = evidence(SHA, ASSESSED)
    acceptance.update(repository="example/repo", unique_run_ids=[assessment], source_workflow_run_id=100,
                      source_workflow_run_attempt=1, canonical_truth_sha256=canonical_json_sha256(canonical),
                      retained_english_pdf={"run_id": assessment, "commit_sha": ASSESSED, "repository": "example/repo",
                                            "human_review_required": True, "client_delivery_allowed": False,
                                            "sha256": sha256(original.read_bytes()).hexdigest(), "size_bytes": original.stat().st_size})
    audit["repository"] = "example/repo"
    closure.write_json(private.parent / "two-service-live-acceptance.json", acceptance)
    closure.write_json(private.parent / "phase1-structured-artifact-audit.json", audit)
    closure.write_json(private.parent / "frontend-production-release-identity.json", release)
    key = f"{SHA}-{RUN}-{ATTEMPT}"
    monkeypatch.setattr(closure.unified, "fixture_identity", lambda: ("example/repo", ASSESSED, "1" * 40))
    receipt = {**closure.unified._FIXED, "repository": "example/repo", "release_sha": SHA,
               "assessed_commit_sha": ASSESSED, "run_id": assessment, "source_workflow_run_id": "100",
               "source_workflow_run_attempt": "1", "workflow_run_id": str(RUN), "workflow_run_attempt": str(ATTEMPT),
               "canonical_truth_sha256": canonical_json_sha256(canonical), "source_receipt_sha256": "6" * 64,
               "candidate_register_sha256": audit["candidate_register_sha256_expected"],
               "english_pdf_sha256": sha256(original.read_bytes()).hexdigest(), "spanish_pdf_sha256": "7" * 64}
    source, source_bytes = zip_record(11, f"unified-production-acceptance-{key}", closure.unified.FILENAME, receipt)
    docs, bodies = {source["name"]: source}, {11: source_bytes}
    labels = ["Vercel", env["NICO_PRODUCTION_BACKEND_STATUS_CONTEXT"], "NICO Mobile Restart Production Proof", "NICO iOS WebKit Paint Proof",
              "NICO Spanish Comprehensive Production Proof", closure.TWO_SERVICE, closure.GREEN_WATCH]
    statuses = [dict(id=i+1, context=label, state="success", description="source:100:1 passed",
                     created_at=START, updated_at=START,
                     target_url=f"https://github.com/{REPOSITORY}/actions/runs/{RUN if label==closure.TWO_SERVICE else 100+i}")
                for i,label in enumerate(labels)]
    closure.write_json(tmp_path / "nico-acceptance-success.json", statuses[5])
    run, jobs = completed_run()
    def api(path, *, binary=False):
        if path.startswith(f"actions/runs/{RUN}/artifacts?name="):
            name = path.partition("?name=")[2].partition("&")[0]
            return {"total_count": 1, "artifacts": [docs[name]]}
        if path.startswith("actions/artifacts/") and binary:
            return bodies[int(path.split("/")[2])]
        return {f"commits/{SHA}/status?per_page=100": {"sha": SHA, "statuses": statuses},
                f"actions/runs/{RUN}/attempts/{ATTEMPT}": run,
                f"actions/runs/{RUN}/attempts/{ATTEMPT}/jobs?per_page=100": jobs}[path]
    monkeypatch.setattr(closure, "git_api", api)
    monkeypatch.setenv("UPLOADED_ACCEPTANCE_ID", str(source["id"]))
    monkeypatch.setenv("UPLOADED_ACCEPTANCE_DIGEST", source["digest"][7:])
    def mode(name):
        monkeypatch.setattr(sys, "argv", ["proof", name])
        closure.main()

    composite = yaml.safe_load((ROOT / ".github/actions/bind-private-completion/action.yml").read_text())
    steps = composite["runs"]["steps"]
    for step in steps[1:]:
        if step.get("id") == "current_head":
            mode("capture")
            outputs = dict(line.split("=",1) for line in Path(env["GITHUB_OUTPUT"]).read_text().splitlines())
        elif step["name"] == "Measure the verified private PDF outputs":
            mode("receipt")
        elif "run" in step:
            local = {name: outputs[expression.split(".outputs.")[1].split()[0]]
                     for name, expression in step.get("env", {}).items()}
            subprocess.run(["bash", "-eu", "-o", "pipefail", "-c", step["run"]],
                           env=dict(os.environ, **local), check=True)

    receipt = json.loads((tmp_path / "nico-four-phase-receipt" / closure.RECEIPT).read_bytes())
    record, raw = zip_record(12, f"private-four-phase-binding-{key}", closure.RECEIPT, receipt)
    docs[record["name"]] = record
    bodies[12] = raw
    mode("verify")
    verified = json.loads(Path("bound-report/verified-closure.json").read_bytes())
    assert verified["closure_archive"]["digest"] == record["digest"]
    assert verified["acceptance_archive"]["id"] == source["id"] and verified["job_completed_at"] == END
    bound = PdfReader("bound-report/" + closure.PHASE12 + ".pdf")
    appendix = "\n".join(page.extract_text() for page in bound.pages[1:])
    assert "Acceptance checks passed" in appendix and "Acceptance completed" not in appendix
    assert verified["reports"]["phase12"]["pages"] == len(bound.pages)
    for identifier in (11, 12):
        previous = bodies[identifier]
        bodies[identifier] += b"corrupt"
        with pytest.raises(ValueError, match="archive identity mismatch"):
            mode("verify")
        bodies[identifier] = previous
    for field, wrong in (("workflow_run_attempt", 1), ("release_sha", ASSESSED), ("acceptance_archive", {}),
                         ("reports", {**receipt["reports"], "source": {"pages": 1, "sha256": "e"*64}})):
        changed = deepcopy(receipt)
        changed[field] = wrong
        docs[record["name"]], bodies[12] = zip_record(12, record["name"], closure.RECEIPT, changed)
        with pytest.raises(ValueError):
            mode("verify")
    docs[record["name"]], bodies[12] = record, raw
    statuses[4]["description"] = "source:999:1 passed"
    with pytest.raises(ValueError, match="contexts did not pass"):
        mode("verify")


@pytest.mark.parametrize("unexpected", [
    "report.pdf", "exports.zip", "screenshot.png", "raw.log", "full-report.json",
    "private-binding-receipt.json/extra.json",
])
def test_extra_archive_member_is_rejected_even_with_valid_git_digest(monkeypatch, unexpected):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(closure.RECEIPT, b"{}")
        archive.writestr(unexpected, b"private fixture data")
    body = buffer.getvalue()
    monkeypatch.setattr(closure, "git_api", lambda *args, **kwargs: body)
    record = {"id": 1, "digest": "sha256:" + sha256(body).hexdigest(), "size_in_bytes": len(body)}
    with pytest.raises(ValueError, match="unexpected receipt archive members"):
        closure.artifact_bytes(record, closure.RECEIPT)


def test_binding_failure_cannot_schedule_an_upload_of_private_outputs():
    action = yaml.safe_load((ROOT / ".github/actions/bind-private-completion/action.yml").read_text())
    steps = action["runs"]["steps"]
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert uploads == [steps[-1]]
    assert steps[-2]["name"] == "Measure the verified private PDF outputs"
    assert uploads[0]["with"]["path"] == "${{ runner.temp }}/nico-four-phase-receipt/private-binding-receipt.json"
    assert uploads[0]["with"]["if-no-files-found"] == "error"
    assert all(step.get("if", "success()") == "success()" and not step.get("continue-on-error") for step in steps)
    downstream = yaml.safe_load((ROOT / ".github/workflows/phase1-completion-bound-report.yml").read_text())
    assert all("actions/upload-artifact" not in step.get("uses", "") for step in downstream["jobs"]["bind"]["steps"])
