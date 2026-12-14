import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts import verify_owned_native_review as gate


SHA = "a" * 40
TREE = "b" * 40


def runs_and_responses():
    result = {}
    runs = []
    variants = ["cpp-only", "c-only", "mixed"]
    pdf_seals = {
        "cpp-only": {"en": "2" * 64, "es-MX": "3" * 64},
        "c-only": {"en": "4" * 64, "es-MX": "5" * 64},
        "mixed": {"en": "6" * 64, "es-MX": "7" * 64},
    }
    for i, variant in enumerate(variants, 1):
        run = dict(id=i, run_attempt=1, head_repository={"full_name": gate.REPO}, head_branch=gate.BRANCH,
                   head_sha=SHA, event="workflow_dispatch", path=".github/workflows/" + gate.WORKFLOW,
                   status="completed", conclusion="success")
        runs.append(run)
        jobs = []
        for index, name in enumerate(("contract-regressions", "owned-project-integration", "exact-source",
                                      "project-baseline-qualification", "llvm-toolchain-inventory")):
            steps = [["Bind owned qualification to NICO before tool setup",
                      "Verify the fixed owned requester qualification contracts"],
                     ["Prepare the ordinary frontend from the reviewed dispatch tree",
                      "Verify missing evidence and expired worker lease on the fixed owned fixture",
                      "Verify private issuance for the fixed owned CTest fixture", "Validate both owned native receipts"], [], [], []][index]
            jobs.append(dict(name=name, id=i * 10 + index, head_sha=SHA, run_id=i, run_attempt=1,
                             status="completed", conclusion="success" if index < 2 else "skipped",
                             steps=[dict(name=s, conclusion="success", status="completed") for s in steps]))
        result[f"actions/runs/{i}/attempts/1/jobs?per_page=100"] = {"total_count": 5, "jobs": jobs}
        result[f"actions/runs/{i}/artifacts?per_page=1"] = {"total_count": 0, "artifacts": []}
        row = {"schema": "nico.owned-requester-native-proof.v4", "application_sha": SHA, "application_tree": TREE,
               "actions": {"run_id": str(i), "attempt": "1"}, "owned_fixture_variant": variant,
               "owned_fixture_commit": gate.FIXTURES[variant].commit, "owned_fixture_tree": gate.FIXTURES[variant].tree,
               "same_run_after_retry_and_restore": True, "ordinary_jobs": 1, "wrong_account_denied": True,
               "reservations": 1, "assessments": 1, "in_flight_resume_verified": True,
               "synthetic_provider": True, "production_dispatch": False, "assessment_run_id": "comprun_5251" + "a"*28,
               "authenticated_worker_jobs": 0, "retained_editions_verified": 0, "missing_evidence_denied": True,
               "revoked_access_tested": True, "worker_evidence": None, "pdf_sha256": {}}
        no_outputs = {"grants": 0, "retained_editions": 0, "renders": 0}
        row.update(missing_evidence_control=no_outputs, mismatched_evidence_control=None,
                   expired_lease_control={"claim_attempts": 1, "dispatch_reservations": 1, "stale_publication_denied": True,
                                          "recovery_redispatch_denied": True, **no_outputs})
        worker = {k: "1" * 64 for k in gate.EVIDENCE}
        worker.update(worker_job_id="workerjob_"+"e"*64, image_manifest=gate.IMAGE_MANIFEST,
                      image_config=gate.IMAGE_CONFIG,
                      target_membership_sha256=hashlib.sha256(gate.canonical_bytes(gate._fixed_target_membership(variant))).hexdigest())
        positive = dict(row, authenticated_worker_jobs=1, retained_editions_verified=2, missing_evidence_denied=True,
                        revoked_access_tested=True, assessment_run_id="comprun_5251" + "b"*28,
                        missing_evidence_control=no_outputs, expired_lease_control=None,
                        mismatched_evidence_control={"wrong_revision": no_outputs, "wrong_run": no_outputs},
                        worker_evidence=worker, pdf_sha256=pdf_seals[variant])
        result[f"inputs-{i}"] = json.dumps([row, positive])
    return runs, result


@pytest.mark.parametrize("control", ["missing", "wrong_revision", "wrong_run", "expired"])
@pytest.mark.parametrize("output", ["retained_editions", "grants", "renders"])
def test_each_failed_evidence_case_requires_its_own_zero_output_counts(control, output):
    _, responses = runs_and_responses()
    rows = json.loads(responses["inputs-1"])
    negative, positive = rows
    if control == "expired":
        observation = negative["expired_lease_control"]
    elif control == "missing":
        observation = positive["missing_evidence_control"]
    else:
        observation = positive["mismatched_evidence_control"][control]
    observation[output] = 1
    with pytest.raises(ValueError, match="owned_denial_control_missing_or_invalid"):
        gate.validate_rows(rows, SHA, TREE, 1, 1)


@pytest.mark.parametrize("mutation", ["none", "fork", "old_head", "old_tree", "missing_step", "legacy_job",
                                     "duplicate_variant", "unbounded_receipt", "private_payload", "forged_image",
                                     "skipped_fixture", "incomplete_step", "no_mismatch", "wrong_json_type", "leaked_grant", "missing_control",
                                     "different_tree", "wrong_attempt", "missing_locale", "missing_population", "stale_schema", "metadata_truncated",
                                     "missed_resume", "duplicate_assessment", "wrong_run_control", "lost_lease", "published_skipped",
                                     "metadata_skipped", "metadata_missing", "metadata_duplicate", "metadata_pdf_changed", "metadata_literal", "metadata_attempt", "rerun", "skipped_exact_binding",
                                     "skipped_frontend_build", "reused_final_seal"])
def test_closed_protected_pr_evidence(mutation):
    runs, responses = runs_and_responses()
    j = responses["actions/runs/1/attempts/1/jobs?per_page=100"]["jobs"]
    k = "inputs-1"
    if mutation == "fork": runs[0]["head_repository"]["full_name"] = "outsider/NICO"
    if mutation == "old_head": runs[1]["head_sha"] = "c"*40
    if mutation == "old_tree": responses[k] = responses[k].replace(TREE, "c"*40)
    if mutation == "rerun": runs[0]["run_attempt"] = 2
    if mutation == "skipped_exact_binding": j[0]["steps"][0]["conclusion"] = "skipped"
    if mutation == "missing_step": j[0]["steps"][1]["conclusion"] = "skipped"
    if mutation == "skipped_frontend_build": j[1]["steps"][0]["conclusion"] = "skipped"
    if mutation == "skipped_fixture": j[1]["steps"][1]["conclusion"] = "skipped"
    if mutation == "published_skipped": j[1]["steps"][2]["conclusion"] = "skipped"
    if mutation == "missed_resume": responses[k] = responses[k].replace('"in_flight_resume_verified": true', '"in_flight_resume_verified": false')
    if mutation == "duplicate_assessment": responses[k] = responses[k].replace('"assessments": 1', '"assessments": 2')
    if mutation == "wrong_run_control": responses[k] = responses[k].replace('"wrong_run":', '"missing_run_control":')
    if mutation == "lost_lease": responses[k] = responses[k].replace('"dispatch_reservations": 1', '"dispatch_reservations": 2')
    if mutation == "incomplete_step": j[1]["steps"][1]["status"] = "in_progress"
    if mutation == "no_mismatch": responses[k] = responses[k].replace('"wrong_revision":', '"missing_revision_control":')
    if mutation == "wrong_json_type": responses[k] = responses[k].replace('"grants": 0', '"grants": false')
    if mutation == "leaked_grant": responses[k] = responses[k].replace('"grants": 0', '"grants": 1')
    if mutation == "missing_control": responses[k] = responses[k].replace('"missing_evidence_control":', '"unexpected_control":')
    if mutation == "different_tree": responses[k] = responses[k].replace(gate.FIXTURES["cpp-only"].tree, "0"*40)
    if mutation == "legacy_job": j[2]["conclusion"] = "success"
    if mutation == "duplicate_variant":
        responses["inputs-2"] = responses[k].replace('"run_id": "1"', '"run_id": "2"')
    if mutation == "reused_final_seal":
        mixed = json.loads(responses["inputs-3"])
        cpp_only = json.loads(responses["inputs-1"])
        mixed[1]["pdf_sha256"]["es-MX"] = cpp_only[1]["pdf_sha256"]["en"]
        responses["inputs-3"] = json.dumps(mixed)
    if mutation == "unbounded_receipt": responses[k] = responses[k].replace('"actions":', '"extra": "redacted", "actions":')
    if mutation == "private_payload": responses["actions/runs/2/artifacts?per_page=1"]["total_count"] = 1
    if mutation == "forged_image": responses[k] = responses[k].replace(gate.IMAGE_CONFIG, "sha256:"+"8"*64)
    if mutation == "wrong_attempt": j[0]["run_attempt"] = 2
    if mutation == "missing_locale": responses[k] = responses[k].replace('"es-MX":', '"missing":')
    if mutation == "missing_population": runs.pop()
    if mutation == "stale_schema": responses[k] = responses[k].replace("proof.v4", "proof.v3")

    def get(path):
        if path.startswith("actions/workflows/"):
            return {"total_count": len(runs), "workflow_runs": copy.deepcopy(runs)}
        if "/jobs?" in path:
            job_run = int(path.split("/")[2])
            jobs = copy.deepcopy(responses[path])
            native = jobs["jobs"][1]
            receipt, pdfs = gate.bounded_metadata(json.loads(responses[f"inputs-{job_run}"]), SHA, TREE, job_run, 1)
            metadata = [{"name": name, "status": "completed", "conclusion": "success"}
                        for name in [gate.PROOF_LABEL + receipt, "Verified private PDF hashes " + pdfs]]
            if job_run == 1:
                if mutation == "metadata_truncated": metadata[0]["name"] = metadata[0]["name"][:-3]
                if mutation == "metadata_skipped": metadata[0]["conclusion"] = "skipped"
                if mutation == "metadata_missing": metadata.pop()
                if mutation == "metadata_duplicate": metadata.append(metadata[0].copy())
                if mutation == "metadata_pdf_changed": metadata[1]["name"] = metadata[1]["name"].replace("2"*64, "5"*64)
                if mutation == "metadata_literal": metadata[0]["name"] = gate.PROOF_LABEL + "${{ steps.retained.outputs.header }}"
                if mutation == "metadata_attempt":
                    variant, _, commitment = receipt.split(" ")
                    pair = dict(zip(["en", "es-MX"], pdfs.split(" "), strict=True))
                    other_attempt = gate.metadata_binding(variant, SHA, TREE, job_run, 2, commitment, pair)
                    metadata[0]["name"] = f"{gate.PROOF_LABEL}{variant} {other_attempt} {commitment}"
            native["steps"].extend(metadata)
            return jobs
        assert path.endswith("artifacts?per_page=1")
        return responses[path]
    if mutation == "none":
        assert set(gate.verify(SHA, TREE, get)) == set(gate.FIXTURES)
    elif mutation == "reused_final_seal":
        with pytest.raises(ValueError, match="^duplicate_owned_pdf$"):
            gate.verify(SHA, TREE, get)
    else:
        with pytest.raises(ValueError):
            gate.verify(SHA, TREE, get)


def test_owned_pr_routes_keep_native_checks_and_disable_public_payloads():
    import yaml

    directory = Path(".github/workflows")
    native = yaml.safe_load((directory / "cpp-full-project-integration.yml").read_text())
    condition = ("github.event_name == 'pull_request' && github.repository == 'BoneManTGRM/NICO' && "
                 "github.event.pull_request.head.repo.full_name == github.repository && "
                 "github.head_ref == 'qualification/owned-requester-evidence' && github.base_ref == 'main'")
    assert native["env"]["OWNED_NATIVE_REVIEW"] == "${{ " + condition + " }}"
    enabled = "env.OWNED_NATIVE_REVIEW == 'true'"
    disabled = "env.OWNED_NATIVE_REVIEW != 'true'"
    jobs = native["jobs"]
    for job in jobs.values():
        for step in job["steps"]:
            if (step.get("with", {}).get("repository") or
                    any(s in step.get("run", "") for s in ("bitcoin-core/", "qualification-input", "git archive"))):
                assert disabled in step["if"]
    exact = next(s for s in jobs["exact-source"]["steps"] if s.get("name", "").startswith("Bind the tested"))
    assert exact["if"] == enabled and "HEAD^2" in exact["run"] and "HEAD^{tree}" in exact["run"]
    proof = next(s for s in jobs["project-baseline-qualification"]["steps"]
                 if "verify_owned_native_review" in s.get("run", ""))
    assert proof["if"] == enabled and "continue-on-error" not in proof
    inventory = jobs["llvm-toolchain-inventory"]["steps"]
    assert inventory[-1]["with"]["path"] == "llvm-inventory-verified.json"
    assert "--bounded-receipt llvm-inventory-verified.json" in inventory[-2]["run"]


@pytest.mark.parametrize("invalid", ["none", "base", "head", "merge", "tree"])
def test_exact_source_job_checks_both_merge_parents_and_tree(tmp_path, invalid):
    import os
    import subprocess
    import yaml

    workflow = yaml.safe_load(Path(".github/workflows/cpp-full-project-integration.yml").read_text())
    step = next(s for s in workflow["jobs"]["exact-source"]["steps"] if s.get("name", "").startswith("Bind the tested"))
    identity = {"GIT_AUTHOR_NAME": "NICO", "GIT_AUTHOR_EMAIL": "fixture@localhost",
                "GIT_COMMITTER_NAME": "NICO", "GIT_COMMITTER_EMAIL": "fixture@localhost"}

    def git(*args, data=""):
        return subprocess.check_output(["git", *args], cwd=tmp_path, input=data, text=True,
                                       env={**os.environ, **identity}).strip()

    git("init", "-q")
    base_tree = git("mktree")
    base = git("commit-tree", base_tree, "-m", "protected base")
    blob = git("hash-object", "-w", "--stdin", data="NICO-owned fixture")
    head_tree = git("mktree", data=f"100644 blob {blob}\tfixture\n")
    head = git("commit-tree", head_tree, "-p", base, "-m", "reviewed changes")
    merge = git("commit-tree", base_tree if invalid == "tree" else head_tree,
                "-p", base, "-p", head, "-m", "tested merge")
    git("checkout", "--quiet", "--detach", merge)
    variables = {"BASE_SHA": head if invalid == "base" else base,
                 "REVIEW_SHA": base if invalid == "head" else head,
                 "GITHUB_SHA": head if invalid == "merge" else merge}
    run = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]], cwd=tmp_path,
                         capture_output=True, env={**os.environ, **variables})
    assert (run.returncode == 0) is (invalid == "none")


@pytest.mark.parametrize("code,accepted", [(200, True), (302, False), (403, False), (404, False)])
def test_public_metadata_reader_uses_no_logs_tokens_or_redirects(monkeypatch, code, accepted):
    from unittest.mock import MagicMock

    client = MagicMock()
    monkeypatch.setattr(gate.requests, "Session", lambda: client)
    client.__enter__.return_value = client
    response = client.get.return_value.__enter__.return_value
    response.status_code = code
    response.iter_content.return_value = [b'{"status": "completed"}']
    if accepted:
        assert gate.api("actions/runs/123/attempts/1/jobs") == {"status": "completed"}
    else:
        with pytest.raises(ValueError):
            gate.api("actions/runs/123/attempts/1/jobs")
    assert client.trust_env is False
    request = client.get.call_args
    assert request.kwargs["allow_redirects"] is False and "headers" not in request.kwargs
    assert "auth" not in request.kwargs and "/logs" not in request.args[0]
    workflow = Path(".github/workflows/cpp-full-project-integration.yml").read_text()
    assert "actions: read" not in workflow and "GH_TOKEN:" not in workflow


def test_job_metadata_written_after_both_receipts_validate(tmp_path, monkeypatch):
    _, responses = runs_and_responses()
    missing, published = json.loads(responses["inputs-1"])
    for kind, row in [("missing", missing), ("published", published)]:
        (tmp_path / f"nico-owned-{kind}.json").write_text(json.dumps(row))
    target = tmp_path / "outputs"
    for name, value in {"RUNNER_TEMP": tmp_path, "GITHUB_OUTPUT": target,
                        "GITHUB_RUN_ID": 1, "GITHUB_RUN_ATTEMPT": 1}.items():
        monkeypatch.setenv(name, str(value))
    gate.export_metadata(SHA, TREE)
    lines = target.read_text().splitlines()
    assert len(lines) == 2 and all(len(line) < 175 for line in lines)
    assert "2"*64 in lines[1] and "3"*64 in lines[1]
    assert not any("workerjob_" in line or "comprun_" in line for line in lines)
    target.unlink()
    (tmp_path / "nico-owned-missing.json").write_text("{}")
    with pytest.raises(ValueError):
        gate.export_metadata(SHA, TREE)
    assert not target.exists()
