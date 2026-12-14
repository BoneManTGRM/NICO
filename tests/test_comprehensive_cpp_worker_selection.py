"""Exercise C++ selection through the installed Comprehensive provider."""
from copy import deepcopy
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from nico import comprehensive_native_providers as native
from nico.assessment_cpp_release_binding import release_binding
from nico.snapshot_execution_inputs import execution_input_manifest
from tests.cpp_release_fixture import retrieval_settings
from nico.comprehensive_native_providers_v5 import install_native_comprehensive_providers


RELEASE = "a" * 40
COMMIT = "b" * 40
TREE = "c" * 40
IMAGE = "sha256:" + "d" * 64


@pytest.fixture
def configured(monkeypatch):
    settings = {
        "NICO_CPP_CONFIGURE_FIRST_ENABLED": "1",
        "NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED": "1",
        "NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID": IMAGE,
        "NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE": RELEASE,
        "NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID": "12345",
        "NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256": "e" * 64,
    }
    settings.update(retrieval_settings(settings))
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha", lambda: RELEASE)
    observed = []

    def start(payload, **kwargs):
        observed.append((deepcopy(payload), deepcopy(kwargs)))
        return {"status": "queued", "scan_id": "scan_selected"}

    monkeypatch.setattr(native, "start_snapshot_scan", start)
    provider = install_native_comprehensive_providers(FastAPI())["scanner_suite"]
    return provider, observed


def context(runtime=False):
    paths = ["CMakeLists.txt", "src/main.cpp"]
    if runtime:
        paths += ["test/functional/test_runner.py", "test/fuzz/test_runner.py",
                  "src/test/fuzz/CMakeLists.txt", "src/test/fuzz/connect_block.cpp"]
    snapshot = {
        "status": "attached", "provider": "github", "repository": "example/project",
        "snapshot_id": "snapshot_cpp", "commit_sha": COMMIT, "tree_sha": TREE,
        "exact_commit_verified": True, "access_mode": "anonymous_public",
        "credential_used": False,
    }
    evidence = {"execution_input_manifest": execution_input_manifest(
        dict(tree_sha=TREE, tree_paths=paths, tree_collection_succeeded=True, tree_truncated=False), snapshot)}
    return {
        "run_id": "comprun_cpp_selection", "repository": "example/project",
        "commit_sha": COMMIT, "evidence_ledger_id": "ledger_cpp",
        "customer_id": "customer_cpp", "project_id": "project_cpp",
        "prior_stage_results": {
            "immutable_repository_snapshot": {"status": "complete", "snapshot": snapshot},
            "repository_and_delivery_evidence": {"status": "complete", "repository_evidence": evidence},
        },
    }


@pytest.mark.parametrize("runtime", [False, True])
def test_comprehensive_enqueues_the_qualified_cpp_child(configured, runtime):
    provider, observed = configured
    original = context(runtime)
    before = deepcopy(original)
    result = provider(original)
    assert result["status"] == "running"
    assert result["client_delivery_allowed"] is False
    payload, kwargs = observed[0]
    contract = kwargs["cpp_contract"]
    assert contract["profile"] == "cpp-configure-first-v2"
    assert contract["image_digest"] == IMAGE
    assert contract["configuration"]["expected_tree_sha"] == TREE
    assert contract["configuration"]["baseline_execution"]["schema"] == "nico.cpp-baseline-execution.v2"
    assert ("runtime_scope" in contract["configuration"]) is runtime
    assert payload["snapshot_commit_sha"] == COMMIT
    assert payload["provider_access_mode"] == "anonymous_public"
    assert payload["provider_credential_used"] is False
    assert original == before


@pytest.mark.parametrize("fault", [
    "disabled", "dispatch_disabled", "wrong_release", "image_missing", "qualification_missing",
    "private", "incomplete_inventory", "wrong_tree", "wrong_commit", "not_cpp", "stage_incomplete",
])
def test_comprehensive_does_not_dispatch_unqualified_cpp(configured, monkeypatch, fault):
    provider, observed = configured
    value = context()
    stages = value["prior_stage_results"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    manifest = stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"]
    if fault == "disabled":
        monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_ENABLED")
    elif fault == "dispatch_disabled":
        monkeypatch.setenv("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED", "0")
    elif fault == "wrong_release":
        monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE", "f" * 40)
    elif fault == "image_missing":
        monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID")
    elif fault == "qualification_missing":
        monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256")
    elif fault == "private":
        snapshot.update(access_mode="authenticated_read_only", credential_used=True)
    elif fault == "incomplete_inventory":
        manifest["inventory_complete"] = False
    elif fault == "wrong_tree":
        manifest["snapshot_tree_sha"] = "f" * 40
    elif fault == "wrong_commit":
        manifest["snapshot_commit_sha"] = "f" * 40
    elif fault == "not_cpp":
        manifest["inventory_paths"] = ["README.md", "app.py"]
    else:
        stages["repository_and_delivery_evidence"]["status"] = "running"
    # Caller-controlled fields must not substitute a qualified internal contract.
    value["cpp_contract"] = {"profile": "untrusted"}
    value["worker_contract"] = {"profile": "untrusted"}
    result = provider(value)
    assert result["status"] == "running"
    assert observed[0][1] == {}
    assert "cpp_contract" not in observed[0][0]
    assert "worker_contract" not in observed[0][0]


def test_existing_failed_scan_is_preserved_without_reselection_or_new_dispatch(configured, monkeypatch):
    provider, observed = configured
    value = context(True)
    value["prior_stage_results"]["dependency_security_static_analysis"] = {"scan_id": "scan_failed"}
    monkeypatch.setattr(native, "get_scan", lambda scan_id: {
        "scan_id": scan_id, "status": "unavailable", "snapshot_match": False,
        "unavailable_data_notes": ["retained checkout failure"],
    })
    monkeypatch.setattr("nico.assessment_cpp_production_selection.select_configure_first_contract",
                        lambda *args, **kwargs: pytest.fail("must not reselect an existing scan"))
    result = provider(value)
    assert result["status"] == "blocked"
    assert result["reason"] == "snapshot_scanner_not_verified"
    assert result["scan_id"] == "scan_failed"
    assert result["unavailable_data_notes"] == ["retained checkout failure"]
    assert observed == []


@pytest.mark.parametrize("paths", [
    ["CMakeLists.txt", "main.c"], ["CMakeLists.txt", "main.cpp"],
    ["CMakeLists.txt", "main.c", "lib.cpp"],
])
def test_scoped_requester_uses_qualified_ctest_contract_at_ordinary_entry(configured, monkeypatch, paths):
    from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE
    from nico.assessment_worker_receipts import validate_contract
    from scripts.owned_requester_cpp_source import FIXTURE_TREE, IMAGE_CONFIG, _contract

    _, observed = configured
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", REQUESTER_CTEST_MODE)
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID", IMAGE_CONFIG)
    for key, value in retrieval_settings(os.environ).items():
        monkeypatch.setenv(key, value)
    app = FastAPI()
    provider = install_native_comprehensive_providers(app)["scanner_suite"]
    value = context()
    value["run_id"] = "comprun_5251" + "1" * 28
    stages = value["prior_stage_results"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    snapshot["tree_sha"] = FIXTURE_TREE
    stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"] = execution_input_manifest(
        dict(tree_sha=FIXTURE_TREE, tree_paths=paths, tree_collection_succeeded=True, tree_truncated=False), snapshot)
    expected = (value["run_id"], value["repository"], COMMIT, value["customer_id"], value["project_id"])
    calls = []

    def authorize(*scope):
        calls.append(scope)
        return scope == expected

    app.state.requester_native_worker_authorized = SimpleNamespace(require=authorize)
    assert provider(value)["status"] == "running"
    assert calls == [expected]
    assert validate_contract(observed[0][1]["cpp_contract"]) == _contract(
        IMAGE_CONFIG, worker_release=release_binding(os.environ, RELEASE))
    assert "authorize_requester" not in observed[0][0]


@pytest.mark.parametrize("failure", ["no_verifier", "denied", "truthy", "wrong_commit", "wrong_repo",
                                      "wrong_release", "malformed_inventory", "incomplete", "off", "session_unavailable", "nonrequester"])
def test_requester_mode_never_falls_back_to_unscoped_execution(configured, monkeypatch, failure):
    from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE

    _, observed = configured
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", REQUESTER_CTEST_MODE)
    app = FastAPI()
    value = context(runtime=True)
    if failure != "nonrequester":
        value["run_id"] = "comprun_5251" + "1" * 28
    provider = install_native_comprehensive_providers(app)["scanner_suite"]
    value["authorize_requester"] = True
    value["cpp_contract"] = {"configuration": {"schema": "spoof"}}
    stages = value["prior_stage_results"]
    manifest = stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"]
    if failure in ("truthy", "denied"):
        app.state.requester_native_worker_authorized = SimpleNamespace(require=lambda *args: 1 if failure == "truthy" else False)
    elif failure == "session_unavailable":
        from nico.self_serve_candidate.native_worker_authority import NativeSessionUnavailable
        def wait_for_requester(*args):
            raise NativeSessionUnavailable()
        app.state.requester_native_worker_authorized = SimpleNamespace(require=wait_for_requester)
    elif failure != "no_verifier":
        app.state.requester_native_worker_authorized = SimpleNamespace(require=lambda *args: pytest.fail("unexpected standing lookup"))
        if failure == "wrong_commit":
            value["commit_sha"] = "0" * 40
        elif failure == "wrong_repo":
            value["repository"] = "example/unbound"
        elif failure == "wrong_release":
            monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE", "0" * 40)
        elif failure == "malformed_inventory":
            manifest["inventory_paths"].append({})
        elif failure == "incomplete":
            manifest["inventory_complete"] = False
        elif failure == "off":
            monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_ENABLED")
    result = provider(value)
    if failure in ("no_verifier", "denied", "truthy", "wrong_commit", "wrong_repo"):
        assert result["reason"] == "requester_native_execution_denied"
        assert result["status"] == "blocked" and observed == []
    elif failure == "session_unavailable":
        assert result["reason"] == "requester_sign_in_required"
        assert result["status"] == "running" and observed == []
    else:
        assert result["status"] == "running"
        assert len(observed) == 1
        assert observed[0][1] == {}


def test_unmounted_selector_cannot_choose_requester_runtime(configured, monkeypatch):
    from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE, select_configure_first_contract
    from tests.test_cpp_production_selection import repo_step

    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", REQUESTER_CTEST_MODE)
    assert select_configure_first_contract(repo_step()) is None


def test_existing_generic_worker_setting_cannot_enroll_private_requesters(configured):
    provider, observed = configured
    value = context(runtime=True)
    value.update(run_id="comprun_5251" + "a" * 28, customer_id="github-user-12", project_id="github-repository-78")
    assert provider(value)["status"] == "running"
    assert observed[0][1] == {}
