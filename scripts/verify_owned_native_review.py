"""Read only same-head, owned manual qualification receipts for the protected PR."""
from hashlib import sha256
import json
import os
import re
import subprocess
from pathlib import Path
import sys

import requests

from nico.self_serve_candidate.run_identity import is_requester_run_id
from nico.assessment_worker_receipts import canonical_bytes
from scripts.owned_requester_cpp_source import FIXTURES, IMAGE_CONFIG, IMAGE_MANIFEST
from scripts.qualify_owned_requester_native import _fixed_target_membership


REPO = "BoneManTGRM/NICO"
BRANCH = "qualification/owned-requester-evidence"
WORKFLOW = "cpp-full-project-integration.yml"
EVIDENCE = {"worker_receipt_sha256", "compiler_sha256", "baseline_sha256", "runtime_sha256",
            "compilation_database_sha256", "target_membership_sha256"}


def require(ok, error):
    if not ok:
        raise ValueError(error)


def api(path):
    # Anonymous public metadata only; no authorization, cookies or redirects.
    url = f"https://api.github.com/repos/{REPO}/{path}"
    with requests.Session() as client:
        client.trust_env = False
        with client.get(url, stream=True, allow_redirects=False, timeout=(8, 35)) as response:
            require(response.status_code == 200, "qualification_evidence_unavailable")
            payload = bytearray()
            for chunk in response.iter_content(65536):
                require(len(payload) + len(chunk) <= 4 * 1024 * 1024, "qualification_evidence_oversize")
                payload.extend(chunk)
            return json.loads(payload)


def validate_rows(rows, sha, tree, run_id, attempt):
    require(len(rows) == 2, "owned_control_pair_required")
    negative, positive = rows
    variant = positive.get("owned_fixture_variant")
    require(variant in FIXTURES, "unrecognized_fixture")
    fixture = FIXTURES[variant]
    fixed = {"application_sha": sha, "application_tree": tree, "actions": {"run_id": str(run_id), "attempt": str(attempt)},
             "owned_fixture_variant": variant, "owned_fixture_commit": fixture.commit,
             "owned_fixture_tree": fixture.tree, "same_run_after_retry_and_restore": True,
             "ordinary_jobs": 1, "reservations": 1, "assessments": 1,
             "in_flight_resume_verified": True, "wrong_account_denied": True, "synthetic_provider": True,
             "production_dispatch": False, "schema": "nico.owned-requester-native-proof.v4"}
    no_outputs = {"grants": 0, "retained_editions": 0, "renders": 0}
    mismatch = {"wrong_revision": no_outputs, "wrong_run": no_outputs}
    expired = {"claim_attempts": 1, "dispatch_reservations": 1, "stale_publication_denied": True,
               "recovery_redispatch_denied": True, **no_outputs}
    keys = {"missing_evidence_control", "mismatched_evidence_control", "expired_lease_control"} | set(fixed) | {"schema", "assessment_run_id", "authenticated_worker_jobs",
                        "retained_editions_verified", "missing_evidence_denied", "revoked_access_tested",
                        "worker_evidence", "pdf_sha256"}
    for row, published in [(negative, False), (positive, True)]:
        expected = dict(fixed, authenticated_worker_jobs=int(published),
                        retained_editions_verified=2 if published else 0,
                        missing_evidence_denied=True, revoked_access_tested=True)
        controls = {"missing_evidence_control": no_outputs,
                    "mismatched_evidence_control": mismatch if published else None,
                    "expired_lease_control": None if published else expired}
        require(all(k in row and canonical_bytes(row[k]) == canonical_bytes(v) for k, v in controls.items()),
                "owned_denial_control_missing_or_invalid")
        require(set(row) == keys and is_requester_run_id(row.get("assessment_run_id"))
                and all(type(row[k]) is type(v) and row[k] == v for k, v in expected.items()),
                "owned_receipt_binding_invalid")
    require(negative["assessment_run_id"] != positive["assessment_run_id"]
            and negative["worker_evidence"] is None and negative["pdf_sha256"] == {},
            "owned_missing_control_invalid")
    worker = positive["worker_evidence"]
    require(isinstance(worker, dict) and set(worker) == EVIDENCE | {"worker_job_id", "image_config", "image_manifest"}
            and worker["image_config"] == IMAGE_CONFIG and worker["image_manifest"] == IMAGE_MANIFEST
            and re.fullmatch(r"workerjob_[0-9a-f]{64}", str(worker["worker_job_id"]))
            and worker["target_membership_sha256"] == sha256(canonical_bytes(_fixed_target_membership(variant))).hexdigest(),
            "qualified_worker_membership_invalid")
    for digests, members in [(positive["pdf_sha256"], {"en", "es-MX"}), ({k: worker[k] for k in EVIDENCE}, EVIDENCE)]:
        require(isinstance(digests, dict) and set(digests) == members
                and all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) for v in digests.values()),
                "owned_evidence_digest_invalid")
    require(len(set(positive["pdf_sha256"].values())) == 2, "identical_pdf_editions")
    return variant


PROOF_LABEL = "Verified owned native receipt "


def metadata_binding(variant, sha, tree, run_id, attempt, commitment, pdfs):
    return sha256(canonical_bytes([variant, sha, tree, str(run_id), str(attempt), commitment, pdfs])).hexdigest()


def bounded_metadata(rows, sha, tree, run_id, attempt):
    """Validate both full receipts on the producer, then expose only fixed-size digests."""
    variant = validate_rows(rows, sha, tree, run_id, attempt)
    digests = rows[1]["pdf_sha256"]
    commitment = sha256(canonical_bytes(rows)).hexdigest()
    binding = metadata_binding(variant, sha, tree, run_id, attempt, commitment, digests)
    return f"{variant} {binding} {commitment}", f"{digests['en']} {digests['es-MX']}"


def read_metadata(steps, sha, tree, run_id, attempt):
    def exactly_one(prefix):
        matches = [step for step in steps if step["name"].startswith(prefix)]
        require(len(matches) == 1 and matches[0].get("status") == "completed"
                and matches[0].get("conclusion") == "success", "owned_metadata_step_required")
        return matches[0]["name"][len(prefix):]

    header = exactly_one(PROOF_LABEL)
    pdfs = exactly_one("Verified private PDF hashes ")
    digest = r"[0-9a-f]{64}"
    identity = re.fullmatch(rf"(c-only|cpp-only|mixed) ({digest}) ({digest})", header)
    pair = re.fullmatch(rf"({digest}) ({digest})", pdfs)
    require(identity and pair and pair[1] != pair[2], "owned_metadata_invalid")
    variant, population, commitment = identity.groups()
    pdf_hashes = {"en": pair[1], "es-MX": pair[2]}
    require(population == metadata_binding(variant, sha, tree, run_id, attempt, commitment, pdf_hashes),
            "owned_metadata_binding_mismatch")
    return variant, commitment, pdf_hashes


def export_metadata(sha, tree):
    rows = []
    for kind in ("missing", "published"):
        path = Path(os.environ["RUNNER_TEMP"]) / f"nico-owned-{kind}.json"
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 8192,
                "owned_control_pair_required")
        rows.append(json.loads(path.read_bytes()))
    run_id = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    require(re.fullmatch(r"[1-9][0-9]{0,19}", run_id) and attempt == "1",
            "invalid_actions_identity")
    header, pdfs = bounded_metadata(rows, sha, tree, run_id, attempt)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
        print(f"header={header}", file=outputs)
        print(f"pdfs={pdfs}", file=outputs)


def verify(sha, tree, get=api):
    require(all(re.fullmatch(r"[a-f0-9]{40}", v) for v in (sha, tree)), "invalid_pr_head")
    runs = get(f"actions/workflows/{WORKFLOW}/runs?branch={BRANCH}&event=workflow_dispatch&head_sha={sha}&per_page=100")
    require(runs["total_count"] == len(FIXTURES) and len(runs["workflow_runs"]) == runs["total_count"],
            "complete_owned_runs_unavailable")
    observed = {}
    seen_run_ids = set()
    seen_commitments = set()
    for run in runs["workflow_runs"]:
        run_id, attempt = run["id"], run["run_attempt"]
        require(all(type(i) is int and i > 0 for i in (run_id, attempt)) and attempt == 1
                and run["head_repository"]["full_name"] == REPO and run["head_branch"] == BRANCH
                and run["head_sha"] == sha and run["event"] == "workflow_dispatch"
                and run["path"] == f".github/workflows/{WORKFLOW}"
                and run["status"] == "completed" and run["conclusion"] == "success",
                "unexpected_or_unsuccessful_owned_run")
        require(run_id not in seen_run_ids, "duplicate_owned_run")
        seen_run_ids.add(run_id)
        jobs = get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
        expected = {"contract-regressions": "success", "owned-project-integration": "success",
                    "exact-source": "skipped", "project-baseline-qualification": "skipped",
                    "llvm-toolchain-inventory": "skipped"}
        require(jobs["total_count"] == len(jobs["jobs"]) == 5 and
                {j["name"]: j["conclusion"] for j in jobs["jobs"]} == expected
                and all(type(j["id"]) is int and j["id"] > 0 and j["head_sha"] == sha
                        and type(j["run_id"]) is int and j["run_id"] == run_id
                        and type(j["run_attempt"]) is int and j["run_attempt"] == attempt
                        and j["status"] == "completed" for j in jobs["jobs"]), "owned_job_population_invalid")
        contract = next(j for j in jobs["jobs"] if j["name"] == "contract-regressions")
        native = next(j for j in jobs["jobs"] if j["name"] == "owned-project-integration")
        for job, step_name in [(contract, "Bind owned qualification to NICO before tool setup"),
                               (contract, "Verify the fixed owned requester qualification contracts"),
                               (native, "Prepare the ordinary frontend from the reviewed dispatch tree"),
                               (native, "Verify missing evidence and expired worker lease on the fixed owned fixture"),
                               (native, "Verify private issuance for the fixed owned CTest fixture"),
                               (native, "Validate both owned native receipts")]:
            executed = [(step.get("status"), step.get("conclusion")) for step in job["steps"] if step["name"] == step_name]
            require(executed == [("completed", "success")],
                    "owned_step_execution_missing")
        artifacts = get(f"actions/runs/{run_id}/artifacts?per_page=1")
        require(artifacts["total_count"] == 0 and artifacts["artifacts"] == [], "unexpected_public_artifact")
        variant, commitment, pdfs = read_metadata(native["steps"], sha, tree, run_id, attempt)
        require(variant not in observed, "duplicate_owned_variant")
        require(commitment not in seen_commitments, "duplicate_owned_receipt")
        seen_commitments.add(commitment)
        observed[variant] = {"run_id": run_id, "attempt": attempt, "job_id": native["id"],
                             "receipt_sha256": commitment, "pdf_sha256": pdfs}
    require(set(observed) == set(FIXTURES), "complete_owned_matrix_unavailable")
    # Each certified final PDF identifies its variant's distinct source commit.
    final_pdf_digests = {digest for row in observed.values() for digest in row["pdf_sha256"].values()}
    require(len(final_pdf_digests) == 2 * len(FIXTURES), "duplicate_owned_pdf")
    return observed


if __name__ == "__main__":
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
    try:
        if sys.argv[1:] == ["--export-job-metadata"]:
            actual_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            require(actual_sha == os.environ["GITHUB_SHA"], "checked_out_source_mismatch")
            export_metadata(actual_sha, tree)
            sys.exit(0)
        require(not sys.argv[1:], "invalid_review_mode")
        result = verify(os.environ["REVIEW_SHA"], tree)
    except (ValueError, TypeError, KeyError, requests.RequestException) as error:
        codes = {
            "complete_owned_runs_unavailable", "unexpected_or_unsuccessful_owned_run",
            "owned_job_population_invalid", "owned_step_execution_missing",
            "unexpected_public_artifact", "duplicate_owned_variant", "duplicate_owned_run",
            "duplicate_owned_receipt", "duplicate_owned_pdf", "complete_owned_matrix_unavailable",
        }
        code = "owned_receipt_verification_failed"
        if type(error) is ValueError and len(error.args) == 1 and type(error.args[0]) is str:
            if error.args[0] in codes:
                code = error.args[0]
        raise SystemExit(f"The three matching hosted qualification receipts could not be verified ({code}).") from None
    print(json.dumps(result, sort_keys=True))
