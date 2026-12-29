from __future__ import annotations

from copy import deepcopy

import pytest

from nico import production_release_gate as gate
from nico.operations_readiness import OPERATIONS_READINESS_SCHEMA
from nico.production_release_gate import (
    FRONTEND_DEPLOYMENT_SCHEMA,
    REQUIRED_WORKFLOWS,
    build_production_release_manifest,
    provider_summary,
    safe_origin,
    sha_matches,
)
from scripts import check_production_release as recorder


RELEASE_SHA = "a" * 40
STALE_SHA = "b" * 40
BACKEND_URL = "https://nico-api.example.com"
FRONTEND_URL = "https://app.example.com"
GENERATED_AT = "2026-07-12T17:30:00Z"


REPO = "BoneManTGRM/NICO"
EN = "Frontend Production Release Proof"
ES = "Spanish Comprehensive Production Proof"
# Synthetic protected-reader output, independent of the observed run list.
PAIR = {EN: (401, 71, 1), ES: (402, 77, 2)}


@pytest.fixture
def authorized_pair(monkeypatch):
    evidence = dict(PAIR)

    def read(repository, sha):
        assert (repository, sha) == (REPO, RELEASE_SHA)
        return evidence

    monkeypatch.setattr(gate, "_protected_reconciliation", read)
    return evidence


def _workflow_runs(sha: str = RELEASE_SHA) -> list[dict]:
    runs = [
        {
            "id": index + 1,
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "event": "pull_request",
            "head_sha": sha,
            "run_number": 100 + index,
            "run_attempt": 1,
            "html_url": f"https://github.com/example/actions/runs/{index + 1}",
        }
        for index, name in enumerate(REQUIRED_WORKFLOWS) if name not in (EN, ES)
    ]
    for name, path, workflow, run, attempt in (
        (EN, "frontend-production-release-proof.yml", 401, 71, 1),
        (ES, "spanish-comprehensive-production-proof.yml", 402, 77, 2),
    ):
        runs.append(dict(name=name, path=".github/workflows/" + path, workflow_id=workflow,
                         id=run, run_attempt=attempt, event="workflow_dispatch", head_branch="main",
                         head_sha=sha, repository={"full_name": REPO}, head_repository={"full_name": REPO},
                         status="completed", conclusion="success"))
    return runs


def _check_runs() -> list[dict]:
    return [
        {
            "name": "Vercel - nicoaudit",
            "status": "completed",
            "conclusion": "success",
            "details_url": "https://vercel.example/deployments/1",
        },
        {
            "name": "Railway",
            "status": "completed",
            "conclusion": "success",
            "details_url": "https://railway.example/deployments/1",
        },
    ]


def _backend(sha: str = RELEASE_SHA) -> dict:
    return {
        "artifact_schema": OPERATIONS_READINESS_SCHEMA,
        "status": "ready",
        "operational_ready": True,
        "blockers": [],
        "deployment": {
            "deployed_commit": sha,
            "matches_expected_build": True,
        },
    }


def _frontend(sha: str = RELEASE_SHA) -> dict:
    return {
        "artifact_schema": FRONTEND_DEPLOYMENT_SCHEMA,
        "status": "ok",
        "provider": "vercel",
        "deployment_environment": "production",
        "frontend_commit": sha,
    }


def _manifest(**overrides):
    values = {
        "repository": "BoneManTGRM/NICO",
        "expected_sha": RELEASE_SHA,
        "main_head_sha": RELEASE_SHA,
        "workflow_runs": _workflow_runs(),
        "check_runs": _check_runs(),
        "commit_statuses": [],
        "backend_readiness": _backend(),
        "frontend_deployment": _frontend(),
        "backend_url": BACKEND_URL,
        "frontend_url": FRONTEND_URL,
        "generated_at": GENERATED_AT,
    }
    values.update(overrides)
    return build_production_release_manifest(**values)


def _failed_ids(manifest: dict) -> set[str]:
    return {item["id"] for item in manifest["checks"] if not item["passed"]}


def test_green_dispatches_without_protected_approval_are_blocked():
    manifest = _manifest()
    assert manifest["reconciled_proofs"] == {}
    assert not manifest["release_ready"] and not manifest["last_known_good_eligible"]
    assert {"workflow_frontend_production_release_proof",
            "workflow_spanish_comprehensive_production_proof"} <= _failed_ids(manifest)


@pytest.mark.parametrize("railway_verified", [None, "2026-07-12T17:29:01Z"])
def test_current_readiness_cannot_authorize_an_earlier_vercel_build(railway_verified):
    # Untrusted observations cannot establish the protected ordering receipt.
    # The current reader denies all requests; it cannot yet validate chronology.
    backend, frontend = _backend(), _frontend()
    backend["deployment"]["verified_at"] = railway_verified
    frontend["build_started_at"] = "2026-07-12T17:29:00Z"
    manifest = _manifest(backend_readiness=backend, frontend_deployment=frontend)
    assert "backend_semantic_readiness" not in _failed_ids(manifest)
    assert not manifest["release_ready"] and not manifest["reconciled_proofs"]


@pytest.mark.parametrize("name", [EN, ES])
@pytest.mark.parametrize(("field", "wrong"), [
    ("head_sha", STALE_SHA), ("workflow_id", 999), ("path", ".github/workflows/other.yml"),
    ("id", 999), ("run_attempt", 3), ("event", "pull_request"), ("conclusion", "skipped"),
])
def test_exact_proof_identity_required(authorized_pair, name, field, wrong):
    runs = _workflow_runs()
    row = next(run for run in runs if run["name"] == name)
    row[field] = wrong
    runs.append(dict(row, id=1001, run_number=999, conclusion="success"))
    manifest = _manifest(workflow_runs=runs)
    assert not manifest["release_ready"] and not manifest["reconciled_proofs"]


@pytest.mark.parametrize("binding", [None, (402, 77, 1), (402, 78, 2), (403, 77, 2)])
def test_incomplete_or_conflicting_reconciliation_blocks_both(authorized_pair, binding):
    if binding is None:
        del authorized_pair[ES]
    else:
        authorized_pair[ES] = binding
    manifest = _manifest()
    assert not manifest["reconciled_proofs"] and not manifest["last_known_good_eligible"]


@pytest.mark.parametrize("drift", ["withdrawn", "different_pair", "rerun"])
def test_recording_rechecks_reconciliation_before_post(authorized_pair, monkeypatch, drift):
    manifest = _manifest()
    assert manifest["release_ready"]
    current = _workflow_runs()
    if drift == "withdrawn":
        authorized_pair.clear()
    else:
        current[-1]["run_attempt"] = 3
        if drift == "different_pair":
            authorized_pair[ES] = (402, 77, 3)
    monkeypatch.setattr(recorder, "collect_github_evidence", lambda *a, **kw: {
        "main_head_sha": RELEASE_SHA, "workflow_runs": current,
    })
    monkeypatch.setattr(recorder, "_request_json", lambda *a, **kw: pytest.fail("unexpected request"))
    result = recorder.record_last_known_good(
        repository=REPO, release_sha=RELEASE_SHA, frontend_url=FRONTEND_URL, backend_url=BACKEND_URL,
        release_identity_sha256=manifest["release_identity_sha256"],
        manifest_proofs=manifest["reconciled_proofs"], token="synthetic",
    )
    assert result == {"status": "blocked", "error_type": "production_proof_drift"}


_REPOSITORY_URL = f"https://api.github.com/repos/{REPO}"
_DEPLOYMENTS = f"{_REPOSITORY_URL}/deployments"
_DEPLOYMENT = {"id": 41, "url": f"{_DEPLOYMENTS}/41", "repository_url": _REPOSITORY_URL,
               "sha": RELEASE_SHA, "environment": "production"}
_STATUSES = f"{_DEPLOYMENTS}/41/statuses"
_STATUS = {"id": 52, "url": f"{_STATUSES}/52", "repository_url": _REPOSITORY_URL,
           "deployment_url": _DEPLOYMENT["url"], "state": "success"}


@pytest.fixture
def record_script(authorized_pair, monkeypatch):
    manifest = _manifest()
    assert manifest["release_ready"]
    monkeypatch.setattr(recorder, "collect_github_evidence", lambda *a, **kw: {
        "main_head_sha": RELEASE_SHA, "workflow_runs": _workflow_runs(),
    })

    def record(*responses):
        pending = list(responses)

        def request(url, *, method="GET", **kwargs):
            expected_url, response = pending.pop(0)
            assert url == expected_url
            assert method == ("POST" if url in (_DEPLOYMENTS, _STATUSES) else "GET")
            if isinstance(response, Exception):
                raise response
            return response, {"status": "ok", "status_code": 201 if method == "POST" else 200}

        # Archived response cases only. No write-capable transport in the reader.
        def transcript(url):
            return request(url, method="POST" if url in (_DEPLOYMENTS, _STATUSES) else "GET")

        assert recorder.record_last_known_good(
            repository=REPO, release_sha=RELEASE_SHA, frontend_url=FRONTEND_URL, backend_url=BACKEND_URL,
            release_identity_sha256=manifest["release_identity_sha256"],
            manifest_proofs=manifest["reconciled_proofs"], token="synthetic",
        ) == {"status": "blocked", "error_type": "independent_writer_required"}
        did, error = recorder._confirmed_object(_DEPLOYMENTS, {
            "repository_url": _REPOSITORY_URL, "sha": RELEASE_SHA, "environment": "production",
        }, transcript=transcript)
        result = dict(status="write_unverified", deployment_id=did)
        if error:
            result.update(stage="deployment", error_type=error)
        else:
            url = f"{_DEPLOYMENTS}/{did}"
            sid, error = recorder._confirmed_object(url + "/statuses", {
                "repository_url": _REPOSITORY_URL, "deployment_url": url, "state": "success",
            }, transcript=transcript)
            result.update(deployment_status_id=sid)
            if error:
                result.update(stage="deployment_status", error_type=error)
            else:
                result.update(status="recorded", repository=REPO, release_sha=RELEASE_SHA)
        assert not pending
        return result

    return record


@pytest.mark.parametrize("invalid", [{}, {"id": True}, {"id": 0}, {"id": -1}, {"id": "52"}])
def test_missing_or_invalid_ids_stop_at_the_attempted_write(record_script, invalid):
    first = record_script((_DEPLOYMENTS, invalid))
    assert first["status"] == "write_unverified" and first["stage"] == "deployment"
    second = record_script((_DEPLOYMENTS, _DEPLOYMENT), (_STATUSES, invalid))
    assert second["status"] == "write_unverified" and second["stage"] == "deployment_status"
    assert second["deployment_id"] == 41 and second["deployment_status_id"] is None


@pytest.mark.parametrize("field,value", [
    ("repository_url", "https://api.github.com/repos/other/NICO"),
    ("sha", STALE_SHA), ("environment", "preview"), ("url", f"{_DEPLOYMENTS}/42"),
])
def test_wrong_deployment_never_receives_success(record_script, field, value):
    result = record_script((_DEPLOYMENTS, {**_DEPLOYMENT, field: value}))
    assert result["status"] == "write_unverified" and result["error_type"] == "identity_mismatch"


@pytest.mark.parametrize("field,value", [
    ("state", "pending"), ("state", "failure"), ("environment", "preview"),
    ("deployment_url", f"{_DEPLOYMENTS}/42"),
    ("repository_url", "https://api.github.com/repos/other/NICO"), ("url", f"{_STATUSES}/53"),
])
def test_wrong_status_cannot_record_release(record_script, field, value):
    result = record_script((_DEPLOYMENTS, _DEPLOYMENT), (_STATUSES, {**_STATUS, field: value}))
    assert result["status"] == "write_unverified" and result["error_type"] == "identity_mismatch"


@pytest.mark.parametrize("response", [TimeoutError(), {"id": 52}, {**_STATUS, "id": 53},
                                      {**_STATUS, "state": "error"}])
def test_inconclusive_exact_readback_never_reposts(record_script, response):
    result = record_script((_DEPLOYMENTS, _DEPLOYMENT), (_STATUSES, {"id": 52}),
                           (_STATUS["url"], response))
    assert result["status"] == "write_unverified" and result["deployment_status_id"] == 52


def test_lost_post_is_not_a_no_write_or_a_retry(record_script):
    first = record_script((_DEPLOYMENTS, TimeoutError()))
    assert first["status"] == "write_unverified" and first["deployment_id"] is None
    second = record_script((_DEPLOYMENTS, _DEPLOYMENT), (_STATUSES, TimeoutError()))
    assert second["status"] == "write_unverified" and second["deployment_id"] == 41


@pytest.mark.parametrize("partial", [False, True])
def test_exact_deployment_and_success_status_required(record_script, partial):
    responses = []
    for collection, obj in ((_DEPLOYMENTS, _DEPLOYMENT), (_STATUSES, _STATUS)):
        responses.append((collection, {"id": obj["id"]} if partial else obj))
        if partial:
            responses.append((obj["url"], obj))
    result = record_script(*responses)
    assert result["status"] == "recorded" and result["repository"] == REPO
    assert result["release_sha"] == RELEASE_SHA
    assert (result["deployment_id"], result["deployment_status_id"]) == (41, 52)


def test_complete_exact_release_is_ready_and_last_known_good_eligible(authorized_pair):
    runs = _workflow_runs()
    runs.append(dict(runs[-1], id=900, run_number=999))
    manifest = _manifest(workflow_runs=runs)
    assert {name: (row["workflow_id"], row["id"], row["run_attempt"])
            for name, row in manifest["reconciled_proofs"].items()} == PAIR

    assert manifest["status"] == "ready"
    assert manifest["release_ready"] is True
    assert manifest["last_known_good_eligible"] is True
    assert manifest["blockers"] == []
    assert len(manifest["release_identity_sha256"]) == 64
    assert len(manifest["manifest_sha256"]) == 64
    assert manifest["backend"]["commit"] == RELEASE_SHA
    assert manifest["frontend"]["commit"] == RELEASE_SHA
    assert manifest["human_review_required"] is True
    assert manifest["client_delivery_allowed"] is False


def test_exact_commit_still_requires_vercel_production_identity(authorized_pair):
    for field, value in (("provider", "unknown"), ("deployment_environment", "preview"),
                         ("deployment_environment", None)):
        frontend = _frontend()
        if value is None:
            del frontend[field]
        else:
            frontend[field] = value
        manifest = _manifest(frontend_deployment=frontend)
        assert "frontend_production_provider" in manifest["blockers"]
        assert manifest["last_known_good_eligible"] is False


def test_stale_frontend_blocks_release_and_cross_deployment_alignment(authorized_pair):
    manifest = _manifest(frontend_deployment=_frontend(STALE_SHA))

    assert manifest["status"] == "blocked"
    assert manifest["release_ready"] is False
    assert {"frontend_release_sha", "frontend_backend_alignment"} <= _failed_ids(manifest)


def test_non_head_release_is_blocked_even_when_deployments_match_it(authorized_pair):
    manifest = _manifest(main_head_sha=STALE_SHA)

    assert manifest["status"] == "blocked"
    assert "release_is_main_head" in manifest["blockers"]


def test_missing_required_workflow_is_not_treated_as_success(authorized_pair):
    runs = [run for run in _workflow_runs() if run["name"] != "Security Audit Evidence"]
    manifest = _manifest(workflow_runs=runs)

    assert manifest["status"] == "blocked"
    assert "workflow_security_audit_evidence" in manifest["blockers"]


def test_latest_failed_workflow_attempt_overrides_older_success(authorized_pair):
    runs = _workflow_runs()
    runs.append(
        {
            "id": 999,
            "name": "NICO CI",
            "status": "completed",
            "conclusion": "failure",
            "event": "pull_request",
            "head_sha": RELEASE_SHA,
            "run_number": 1000,
            "run_attempt": 1,
        }
    )
    manifest = _manifest(workflow_runs=runs)

    assert manifest["status"] == "blocked"
    assert "workflow_nico_ci" in manifest["blockers"]


def test_provider_failure_or_missing_provider_blocks_release(authorized_pair):
    failed = deepcopy(_check_runs())
    failed[0]["conclusion"] = "failure"
    manifest = _manifest(check_runs=failed)

    assert manifest["status"] == "blocked"
    assert "provider_vercel" in manifest["blockers"]

    missing = _manifest(check_runs=[_check_runs()[0]])
    assert "provider_railway" in missing["blockers"]


def test_commit_status_success_can_supply_provider_evidence(authorized_pair):
    manifest = _manifest(
        check_runs=[],
        commit_statuses=[
            {"context": "Vercel", "state": "success", "target_url": "https://vercel.example/1"},
            {"context": "Railway", "state": "success", "target_url": "https://railway.example/1"},
        ],
    )

    assert manifest["status"] == "ready"


def test_real_railway_style_context_matches_safe_target_origin_only(authorized_pair):
    statuses = [
        {
            "context": "Vercel",
            "state": "success",
            "target_url": "https://vercel.com/acme/nico/deployment?token=discarded",
        },
        {
            "context": "successful-cat - NICO",
            "state": "success",
            "target_url": (
                "https://railway.com/project/project-id/service/service-id"
                "?id=deployment-id&environmentId=environment-id#details"
            ),
        },
    ]

    providers = provider_summary([], statuses)
    manifest = _manifest(check_runs=[], commit_statuses=statuses)
    railway_observation = providers["railway"]["observations"][0]

    assert providers["railway"]["matched"] is True
    assert providers["railway"]["passed"] is True
    assert railway_observation["name"] == "successful-cat - NICO"
    assert railway_observation["url"] == "https://railway.com"
    assert "project-id" not in repr(providers)
    assert "deployment-id" not in repr(providers)
    assert "environment-id" not in repr(providers)
    assert "?" not in railway_observation["url"]
    assert manifest["status"] == "ready"
    assert manifest["providers"]["railway"]["observations"][0]["url"] == "https://railway.com"


def test_unrelated_domain_does_not_impersonate_railway():
    providers = provider_summary(
        [],
        [
            {
                "context": "successful-cat - NICO",
                "state": "success",
                "target_url": "https://railway.com.attacker.example/project/1",
            }
        ],
    )

    assert providers["railway"]["matched"] is False
    assert providers["railway"]["passed"] is False


def test_malformed_or_degraded_backend_readiness_blocks_release(authorized_pair):
    malformed = _manifest(backend_readiness={"status": "ready", "operational_ready": True})
    assert "backend_readiness_schema" in malformed["blockers"]

    degraded_backend = _backend()
    degraded_backend["status"] = "degraded"
    degraded_backend["operational_ready"] = False
    degraded = _manifest(backend_readiness=degraded_backend)
    assert "backend_semantic_readiness" in degraded["blockers"]


def test_manifest_hashing_is_deterministic_for_identical_evidence():
    first = _manifest()
    second = _manifest()

    assert first["release_identity_sha256"] == second["release_identity_sha256"]
    assert first["manifest_sha256"] == second["manifest_sha256"]

    changed = _manifest(frontend_deployment=_frontend(STALE_SHA))
    assert changed["release_identity_sha256"] != first["release_identity_sha256"]
    assert changed["manifest_sha256"] != first["manifest_sha256"]


def test_sha_matching_and_safe_origin_fail_closed():
    assert sha_matches(RELEASE_SHA, RELEASE_SHA)
    for length in (7, 12, 39):
        assert not sha_matches(RELEASE_SHA, RELEASE_SHA[:length])
    assert not sha_matches(RELEASE_SHA, STALE_SHA)
    assert not sha_matches("bad", RELEASE_SHA)
    assert safe_origin("https://app.example.com/path?token=hidden") == "https://app.example.com"
    assert safe_origin("http://app.example.com") == ""
    assert safe_origin("https://user:pass@app.example.com") == ""


def _warning_manifest(warnings, *, status="degraded", operational_ready=False):
    backend = _backend()
    backend.update(status=status, operational_ready=operational_ready, warnings=warnings)
    return _manifest(backend_readiness=backend)


def test_readiness_warning_diagnostics_remain_fail_closed(authorized_pair):
    manifest = _warning_manifest(["backup_restore_verified"])
    assert manifest["backend"]["readiness_warnings"] == {
        "ids": ["backup_restore_verified"], "omitted": False,
    }
    assert manifest["blockers"] == ["backend_semantic_readiness"]
    assert manifest["release_ready"] is False
    assert manifest["human_review_required"] is True
    assert manifest["client_delivery_allowed"] is False


def test_distinct_retained_warnings_change_evidence_hashes():
    first = _warning_manifest(["backup_restore_verified"])
    second = _warning_manifest(["scanner_recovery_queue_clear"])
    assert first["release_identity_sha256"] != second["release_identity_sha256"]
    assert first["manifest_sha256"] != second["manifest_sha256"]


def test_warning_summary_never_copies_unknown_payloads():
    import json

    marker = "synthetic_private_payload"
    manifest = _warning_manifest([marker, {"token": marker}, [marker], None, 1])
    assert marker not in json.dumps(manifest)
    assert manifest["backend"]["readiness_warnings"] == {"ids": [], "omitted": True}


def test_warning_diagnostics_preserve_readiness_acceptance_semantics(authorized_pair):
    values = [None, {}, "", False, 1, ["backup_restore_verified"], ["unknown"], [{}]]
    for status in ("ready", "blocked", "degraded", "missing"):
        for operational_ready in (True, False, None, 1, "true"):
            for warnings in values:
                manifest = _warning_manifest(warnings, status=status, operational_ready=operational_ready)
                expected = status == "ready" and operational_ready is True
                assert manifest["release_ready"] is expected
                assert ("backend_semantic_readiness" in manifest["blockers"]) is not expected


def test_warning_summary_is_bounded_sorted_and_deduplicated():
    manifest = _warning_manifest(["backup_restore_verified"] * 64 + ["scanner_recovery_queue_clear"])
    assert manifest["backend"]["readiness_warnings"] == {
        "ids": ["backup_restore_verified"], "omitted": True,
    }
    assert _warning_manifest(["operator_admin_configured", "backup_restore_verified"]) == _warning_manifest(
        ["backup_restore_verified", "operator_admin_configured", "backup_restore_verified"]
    )
