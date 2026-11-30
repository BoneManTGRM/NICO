from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import time

import pytest

from nico.assessment_worker_jobs import JobIdentity
from nico.assessment_worker_receipts import canonical_bytes
from scripts.owned_requester_cpp_source import FIXTURE_COMMIT, FIXTURE_POPULATION, FIXTURE_TREE, IMAGE_CONFIG, IMAGE_MANIFEST, owned_source
from tests.test_self_serve_requester_handoff import FORM


def test_owned_native_worker_failure_only_exposes_source_locations_and_known_codes():
    from scripts.qualify_owned_requester_native import OwnedWorkerFailure, _worker_failure_marker

    run = "comprun_5251" + "a" * 28
    try:
        raise ValueError("private report contents")
    except ValueError as error:
        assert _worker_failure_marker(error) == "ValueError"
    marker = "worker_http_rejected assessment_worker_consumer.py:165"
    assert str(OwnedWorkerFailure(run, marker)) == f"{run} {marker}"
    for malformed in ("worker_private report.py:3", "ValueError private.py:1",
                      "AssertionError /tmp/secret:1", "ValueError worker_secret", ""):
        assert str(OwnedWorkerFailure(run, malformed)) == "details unavailable"
    assert str(OwnedWorkerFailure("foreign", marker)) == "details unavailable"


def test_owned_requester_uses_exact_materializer_and_rejects_foreign_job(tmp_path, monkeypatch):
    pulls = []
    def verified_pull(config, manifest, repo, root, checkpoint):
        pulls.append((config, manifest, repo, root))
        return {"image_config_id": config, "image_manifest": manifest}
    monkeypatch.setattr("scripts.owned_requester_cpp_source.provision_image", verified_pull)
    contract, acquire, names = owned_source(tmp_path, IMAGE_CONFIG)
    identity = JobIdentity("github-user-12", "github-repository-78", "comprun_5251" + "1" * 28,
                           "owned-scan", FORM["repository"], FIXTURE_COMMIT,
                           sha256(canonical_bytes(contract)).hexdigest(), "a" * 40)
    job = {"identity": asdict(identity), "contract": contract, "deadline_epoch": time.time() + 30,
           "source_access": {"mode": "anonymous_public", "credential_used": False}}
    dest = tmp_path / "worker"
    dest.mkdir(mode=0o700)
    source, evidence = acquire(job, dest, lambda: None)
    assert evidence["commit_sha"] == FIXTURE_COMMIT and evidence["tree_sha"] == FIXTURE_TREE
    assert evidence["image_config_id"] == IMAGE_CONFIG and evidence["image_manifest"] == IMAGE_MANIFEST
    assert evidence["population_sha256"] == FIXTURE_POPULATION and evidence["materialized_count"] == len(names) == 7
    assert {name: sha256((source / name).read_bytes()).hexdigest() for name in names} == evidence["inputs"]
    assert evidence["assessed_code_executed"] is False and not evidence["excluded_entries"]
    for field, replacement in (("repository_id", "another/repository"), ("revision", "b" * 40),
                               ("contract_sha256", "e" * 64)):
        foreign = deepcopy(job)
        foreign["identity"][field] = replacement
        with pytest.raises(ValueError, match="owned_source_job_mismatch"):
            acquire(foreign, dest, lambda: None)
    changed = deepcopy(job)
    changed["contract"]["image_digest"] = "sha256:" + "f" * 64
    with pytest.raises(ValueError, match="owned_source_job_mismatch"):
        acquire(changed, dest, lambda: None)
    assert pulls == [(IMAGE_CONFIG, IMAGE_MANIFEST, "BoneManTGRM/NICO", dest)]


def test_owned_native_receipt_binds_worker_downloads_and_hosted_attempt():
    from scripts.qualify_owned_requester_native import _receipt_identity

    run, release = "comprun_5251" + "1" * 28, "a" * 40
    binding = {"assessment_run_id": run, "application_sha": release, "source_sha": FIXTURE_COMMIT}
    worker = dict(binding, worker_receipt_sha256="1" * 64, compiler_sha256="2" * 64,
                  baseline_sha256="3" * 64, runtime_sha256="4" * 64)
    pdfs = {"en": b"%PDF-owned-en", "es-MX": b"%PDF-owned-es"}
    environment = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "BoneManTGRM/NICO", "GITHUB_SHA": release,
                   "GITHUB_RUN_ID": "11", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_EVENT_NAME": "workflow_dispatch",
                   "GITHUB_REF": "refs/heads/qualification/owned-requester-evidence"}
    def receipt(evidence=worker, editions=pdfs, env=environment):
        return _receipt_identity(run, release, evidence, editions, positive=True, environ=env)

    result = receipt()
    assert result["actions"] == {"run_id": "11", "attempt": "2"}
    assert result["assessment_run_id"] == run and result["application_sha"] == release
    assert result["owned_fixture_commit"] == FIXTURE_COMMIT and result["owned_fixture_tree"] == FIXTURE_TREE
    assert result["pdf_sha256"] == {locale: sha256(raw).hexdigest() for locale, raw in pdfs.items()}
    assert result["worker_evidence"] == {key: worker[key] for key in worker if key not in binding}
    for key, wrong in (("assessment_run_id", "comprun_5251" + "2" * 28), ("source_sha", "b" * 40),
                       ("application_sha", "b" * 40), ("runtime_sha256", "bad"), ("raw_log", "private")):
        with pytest.raises(ValueError):
            receipt(evidence=dict(worker, **{key: wrong}))
    for key, wrong in (("GITHUB_SHA", "b" * 40), ("GITHUB_RUN_ATTEMPT", "0"), ("GITHUB_REF", "refs/heads/main")):
        with pytest.raises(ValueError):
            receipt(env=dict(environment, **{key: wrong}))
    with pytest.raises(ValueError):
        receipt(editions={"en": pdfs["en"]})
    with pytest.raises(ValueError):
        receipt(editions=dict(pdfs, en=b"raw report content"))
    with pytest.raises(ValueError):
        receipt(editions=dict(pdfs, en=pdfs["es-MX"]))
    missing = _receipt_identity(run, release, None, {}, positive=False, environ={})
    assert missing["worker_evidence"] is None and missing["pdf_sha256"] == {} and missing["actions"] is None
