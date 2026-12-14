"""Inert requester selection and worker provenance checks, without a provider, registry or dispatch."""
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest

from nico.assessment_cpp_production_selection import (
    REQUESTER_CTEST_MODE, configure_first_readiness, select_configure_first_contract,
)
from nico.assessment_worker_jobs import _digest
from nico.assessment_worker_receipts import validate_contract, validate_receipt
from nico.snapshot_execution_inputs import execution_input_manifest
from tests.test_cpp_production_selection import RELEASE, TREE, env, repo_step

REFERENCE = "ghcr.io/bonemantgrm/nico/assessment-cppcheck@sha256:" + "a" * 64
OTHER_REFERENCE = REFERENCE[:-1] + "b"


def settings():
    values = {**env(), "NICO_CPP_CONFIGURE_FIRST_ENABLED": REQUESTER_CTEST_MODE}
    from tests.cpp_release_fixture import retrieval_settings

    return values | retrieval_settings(values, manifest=REFERENCE)


def candidate():
    step = repo_step()
    step["repository_evidence"]["execution_input_manifest"] = execution_input_manifest(
        dict(tree_sha=TREE, tree_paths=["CMakeLists.txt", "main.c"], tree_collection_succeeded=True, tree_truncated=False),
        step["repository_snapshot"])
    return step


@pytest.mark.parametrize("fault", [
    "hash", "duplicate", "excluded_unit", "excluded_root", "credential", "access", "missing_source",
    "evidence_credential", "evidence_binding", "evidence_identity", "evidence_origin",
])
def test_requester_admission_requires_usable_source_inventory_before_standing(fault):
    step = candidate()
    seen = []
    manifest = step["repository_evidence"]["execution_input_manifest"]
    if fault == "hash":
        manifest["inventory_paths"].append("stale.cpp")
    elif fault == "missing_source":
        step["repository_evidence"]["required_source_evidence_complete"] = False
    elif fault.startswith("evidence_"):
        step["repository_evidence"].update({
            "evidence_credential": {"provider_credential_used": True},
            "evidence_binding": {"provider_access_binding_consistent": False},
            "evidence_identity": {"snapshot_commit_sha": "c" * 40},
            "evidence_origin": {"repository_provider": "gitlab"},
        }[fault])
    elif fault == "credential":
        step["repository_snapshot"]["provider_credential_used"] = True
    elif fault == "access":
        step["repository_snapshot"]["provider_access_mode"] = "authenticated_read_only"
    else:
        if fault == "duplicate":
            manifest["inventory_paths"].append("main.c")
        else:
            manifest["excluded_paths"] = ["main.c" if fault == "excluded_unit" else "CMakeLists.txt"]
        manifest.pop("manifest_sha256")
        manifest["manifest_sha256"] = _digest(manifest)
    result = select_configure_first_contract(step, environ=settings(), release_revision=RELEASE,
                                             authorize_requester=lambda value: seen.append(value) or True)
    assert result is None and not seen


def selected():
    return select_configure_first_contract(candidate(), environ=settings(), release_revision=RELEASE,
                                           authorize_requester=lambda _: True)


def test_selection_freezes_release_binding_and_hides_values_from_readiness():
    values = settings()
    readiness = configure_first_readiness(environ=values, release_revision=RELEASE)
    assert readiness["selection_settings_valid"] and not readiness["native_run_success_inferred"]
    assert REFERENCE not in str(readiness) and RELEASE not in str(readiness)
    contract = selected()
    assert contract["configuration"]["expected_tree_sha"] == TREE
    assert contract["configuration"]["worker_release"] == {
        "source_tree_sha": "7" * 40, "retrieval_sha256": values["NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_SHA256"],
        "source_sha": RELEASE, "image_manifest": REFERENCE, "image_config_id": contract["image_digest"],
        "qualification_run_id": 12345, "qualification_artifact_sha256": "e" * 64,
    }
    assert validate_contract(contract) == contract
    for key, value in (("image_config_id", "sha256:" + "b" * 64), ("image_manifest", "latest"),
                       ("qualification_run_id", True), ("qualification_artifact_sha256", "bad"),
                       ("source_sha", "main"), ("source_tree_sha", "invalid"),
                       ("retrieval_sha256", True), ("unsupported", "value")):
        broken = deepcopy(contract)
        broken["configuration"]["worker_release"][key] = value
        with pytest.raises(ValueError):
            validate_contract(broken)


@pytest.mark.parametrize("fault", [None, "other_manifest", "other_release", "absent_binding",
                                   "assessed_tree", "missing_release_tree"])
def test_launcher_checks_pinned_manifest_before_pull_or_source(monkeypatch, tmp_path, fault):
    from nico import assessment_worker_launch as launch, assessment_worker_source as source

    contract = selected()
    if fault == "absent_binding":
        contract["configuration"].pop("worker_release", None)
    reference = OTHER_REFERENCE if fault == "other_manifest" else REFERENCE
    revision = "e" * 40 if fault == "other_release" else RELEASE
    if fault == "missing_release_tree":
        monkeypatch.delenv("NICO_WORKER_RELEASE_TREE_SHA", raising=False)
    else:
        monkeypatch.setenv("NICO_WORKER_RELEASE_TREE_SHA", TREE if fault == "assessed_tree" else "7" * 40)
    monkeypatch.setattr(launch, "actions_identity", lambda: ("BoneManTGRM/NICO", revision))
    monkeypatch.setattr(launch, "consume_one_job",
                        lambda transport, acquire: acquire({"contract": contract}, tmp_path, lambda: None))
    monkeypatch.delenv("NICO_WORKER_IMAGE_PULL_TOKEN", raising=False)
    pull = Mock(return_value={})
    acquire = Mock(return_value=(tmp_path, {}))
    monkeypatch.setattr(launch, "provision_image", pull)
    monkeypatch.setattr(source, "acquire_public_github_inputs", acquire)
    args = ("workerjob_" + "a" * 64, "https://backend.example.invalid", reference)
    if fault:
        with pytest.raises(ValueError, match="worker_image_release_mismatch"):
            launch.run(*args)
        pull.assert_not_called()
        acquire.assert_not_called()
    else:
        assert launch.run(*args) == (tmp_path, {})
        assert pull.call_args.args[:2] == (contract["image_digest"], REFERENCE)
        acquire.assert_called_once()


@pytest.mark.parametrize("fault", [None, "other_manifest", "other_release", "absent_provisioning"])
def test_receipt_requires_matching_retrieved_manifest_on_incomplete_results(fault):
    from tests.test_cpp_configure_first_execution import incomplete_receipt

    identity, _, receipt = incomplete_receipt(runtime=True)
    contract = selected()
    identity = replace(identity, release_revision="f" * 40 if fault == "other_release" else RELEASE,
                       contract_sha256=_digest(contract))
    receipt.update(identity=asdict(identity), image_digest=contract["image_digest"],
                   configuration_sha256=_digest(contract["configuration"]))
    if fault != "absent_provisioning":
        receipt["provisioning"] = {
            "schema": "nico.worker-provisioning.v2", "source_method": "nico.github_https_tree_materialization.v2",
            "commit_sha": identity.revision, "tree_sha": TREE, "population_sha256": _digest(receipt["target_hashes"]),
            "required_count": 2, "materialized_count": 2, "source_bytes": 128,
            "freeze_point": "after_materialization_before_configuration", "excluded_count": 0,
            "excluded_sha256": _digest([]), "image_manifest": OTHER_REFERENCE if fault == "other_manifest" else REFERENCE,
            "image_config_id": contract["image_digest"],
        }
    args = (identity, contract, receipt["lease_id"], receipt["worker_id"], receipt)
    if fault:
        with pytest.raises(ValueError, match="worker_provisioning_binding_invalid"):
            validate_receipt(*args)
    else:
        _, row, _ = validate_receipt(*args)
        assert row["completed"] is False
        assert row["worker_provenance"]["worker_release"] == contract["configuration"]["worker_release"]


@pytest.mark.parametrize("variant", ["c-only", "cpp-only", "mixed"])
def test_owned_controls_bind_their_local_claim_without_enabling_dispatch(tmp_path, monkeypatch, variant):
    from nico.assessment_worker_jobs import JobConflict, JobIdentity
    from nico.self_serve_candidate import native_worker_authority as authority
    from scripts.owned_requester_cpp_source import (
        FIXTURES, IMAGE_CONFIG, IMAGE_MANIFEST, fixture_claim_settings, fixture_release_settings, owned_source,
    )

    fixture = FIXTURES[variant]
    plan, _, _ = owned_source(tmp_path, IMAGE_CONFIG, variant=variant, release=RELEASE)
    release = plan["configuration"]["worker_release"]
    assert release["image_manifest"] == IMAGE_MANIFEST
    assert release["source_sha"] == RELEASE
    backend = fixture_release_settings(RELEASE, IMAGE_CONFIG)
    assert "NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED" not in backend
    assert "NICO_CPP_CONFIGURE_FIRST_ENABLED" not in backend
    scope = JobIdentity("github-user-1", "github-repository-2", "comprun_5251" + "1" * 28, "owned-scan",
                        "owned/control", fixture.commit, _digest(plan), RELEASE)
    checker = Mock()
    checker.require.return_value = True
    monkeypatch.setattr(authority, "environ", fixture_claim_settings(RELEASE, IMAGE_CONFIG))
    authority.require_requester_claim(scope, plan, None, checker)
    checker.require.assert_called_once()
    checker.require.reset_mock()
    del plan["configuration"]["worker_release"]
    with pytest.raises(JobConflict, match="worker_requester_qualification_required"):
        authority.require_requester_claim(replace(scope, contract_sha256=_digest(plan)), plan, None, checker)
    checker.require.assert_not_called()


def test_release_drift_between_selection_and_enqueue_fails_before_worker_creation(monkeypatch):
    from nico.assessment_worker_receipts import prepare_snapshot_scan

    plan = selected()
    monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha", lambda: "f" * 40)
    with pytest.raises(ValueError, match="worker_image_release_mismatch"):
        prepare_snapshot_scan({"provider_access_mode": "anonymous_public", "provider_credential_used": False}, plan)


def _repin(values, **changes):
    # A matching file checksum alone cannot resolve contradictory identities.
    data = json.loads(values["NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON"])
    for name, value in changes.items():
        if value is None:
            data.pop(name)
        else:
            data[name] = value
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
    values["NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON"] = raw
    values["NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_SHA256"] = sha256(raw.encode()).hexdigest()


@pytest.mark.parametrize(("name", "value"), [
    ("source_tree_sha", None), ("source_tree_sha", TREE),
    ("source_sha", "e" * 40), ("controller_source_sha", "f" * 40),
    ("publication_run_id", 12345), ("publication_run_id", 0), ("publication_run_id", True),
    ("retrieval_run_id", None), ("retrieval_run_id", 12345), ("retrieval_run_id", 12),
    ("retrieval_run_id", 0), ("retrieval_run_id", True), ("retrieval_run_id", []),
    ("qualification_artifact_id", None), ("qualification_artifact_id", "56"), ("qualification_artifact_id", 0),
    ("publication_artifact_id", None), ("publication_artifact_id", 56), ("publication_artifact_id", 0),
    ("publication_artifact_id", True), ("publication_artifact_id", "57"),
    ("publication_artifact_sha256", None), ("publication_artifact_sha256", "D" * 64),
    ("publication_sha256", None), ("publication_sha256", "a" * 63), ("publication_sha256", 1),
    ("qualification_workflow_ref", None),
    ("qualification_workflow_ref", "BoneManTGRM/NICO/.github/workflows/cpp-full-project-publication.yml@refs/heads/main"),
    ("qualification_workflow_ref", "BoneManTGRM/NICO/.github/workflows/cpp-full-project-retrieval.yml@refs/heads/main"),
    ("workflow_ref", "BoneManTGRM/NICO/.github/workflows/cpp-full-project-retrieval.yml@refs/heads/main"),
    ("retrieval_workflow_ref", None),
    ("retrieval_workflow_ref", "BoneManTGRM/NICO/.github/workflows/cpp-full-project-publication.yml@refs/heads/main"),
    ("retrieval_workflow_ref", "BoneManTGRM/NICO/.github/workflows/cpp-worker-image-retrieval.yml@refs/heads/main"),
    *((stage + "_run_attempt", attempt) for stage in ("qualification", "publication", "retrieval")
      for attempt in (None, True, 1.0, "1", 2)),
])
def test_retrieval_checksum_cannot_replace_release_or_qualification_identities(name, value):
    values = settings()
    _repin(values, **{name: value})
    readiness = configure_first_readiness(environ=values, release_revision=RELEASE)
    assert not readiness["selection_settings_valid"]
    assert select_configure_first_contract(candidate(), environ=values, release_revision=RELEASE,
                                          authorize_requester=lambda _: pytest.fail("unexpected standing lookup")) is None


@pytest.mark.parametrize("stage", ["publication", "retrieval"])
def test_later_run_cannot_replace_the_independently_pinned_qualification(stage):
    values = settings()
    data = json.loads(values["NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON"])
    # The runs remain distinct and the checksum is valid, but the qualification
    # run no longer matches the independently protected release setting.
    other = stage + "_run_id"
    _repin(values, qualification_run_id=data[other], **{other: data["qualification_run_id"]})
    assert not configure_first_readiness(environ=values, release_revision=RELEASE)["selection_settings_valid"]


def test_release_tree_pin_is_independent_of_assessed_tree():
    values = settings()
    values.pop("NICO_CPP_CONFIGURE_FIRST_QUALIFIED_TREE_SHA")
    assert not configure_first_readiness(environ=values, release_revision=RELEASE)["selection_settings_valid"]
    values["NICO_CPP_CONFIGURE_FIRST_QUALIFIED_TREE_SHA"] = TREE
    assert not configure_first_readiness(environ=values, release_revision=RELEASE)["selection_settings_valid"]


@pytest.mark.parametrize("changes", [
    {"publication_run_id": 678}, {"qualification_artifact_id": 444}, {"recipe_sha256": "f" * 64},
    {"retrieval_run_id": 679}, {"publication_artifact_id": 445},
    {"publication_artifact_sha256": "f" * 64}, {"publication_sha256": "e" * 64},
    {"source_tree_sha": "5" * 40},
])
def test_new_verified_retrieval_cannot_take_over_an_existing_request(monkeypatch, changes):
    from nico.assessment_worker_jobs import JobConflict, JobIdentity
    from nico.self_serve_candidate import native_worker_authority as authority

    plan = selected()
    values = settings()
    _repin(values, **changes)
    if "source_tree_sha" in changes:
        values["NICO_CPP_CONFIGURE_FIRST_QUALIFIED_TREE_SHA"] = changes["source_tree_sha"]
    assert configure_first_readiness(environ=values, release_revision=RELEASE)["selection_settings_valid"]
    monkeypatch.setattr(authority, "environ", values)
    scope = JobIdentity("github-user-1", "github-repository-2", "comprun_5251" + "1" * 28, "owned-scan",
                        "owned/control", "d" * 40, _digest(plan), RELEASE)
    checker = Mock()
    checker.require.return_value = True
    with pytest.raises(JobConflict, match="worker_requester_qualification_required"):
        authority.require_requester_claim(scope, plan, None, checker)
    checker.require.assert_not_called()


def test_replacement_retrieval_is_rechecked_before_enqueue(monkeypatch):
    from nico.assessment_worker_receipts import prepare_snapshot_scan

    plan = selected()
    values = settings()
    monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha", lambda: RELEASE)
    scan = dict(customer_id="github-user-1", project_id="github-repository-2", run_id="comprun_5251" + "1" * 28,
                repository="owned/control", snapshot_commit_sha="d" * 40, provider_access_mode="anonymous_public",
                provider_credential_used=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    _, frozen, identity = prepare_snapshot_scan(scan, plan)
    assert frozen == plan and identity.contract_sha256 == _digest(plan)
    _repin(values, qualification_artifact_id=444)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="worker_image_release_mismatch"):
        prepare_snapshot_scan(scan, plan)
