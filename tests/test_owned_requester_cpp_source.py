from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import time

import pytest

from nico.assessment_worker_jobs import JobIdentity
from nico.assessment_worker_receipts import canonical_bytes
from scripts.owned_requester_cpp_source import FIXTURE_COMMIT, FIXTURE_POPULATION, FIXTURE_TREE, owned_source
from tests.test_self_serve_requester_handoff import FORM


def test_owned_requester_uses_exact_materializer_and_rejects_foreign_job(tmp_path):
    contract, acquire, names = owned_source(tmp_path, "sha256:" + "d" * 64)
    identity = JobIdentity("github-user-12", "github-repository-78", "comprun_5251" + "1" * 28,
                           "owned-scan", FORM["repository"], FIXTURE_COMMIT,
                           sha256(canonical_bytes(contract)).hexdigest(), "a" * 40)
    job = {"identity": asdict(identity), "contract": contract, "deadline_epoch": time.time() + 30,
           "source_access": {"mode": "anonymous_public", "credential_used": False}}
    dest = tmp_path / "worker"
    dest.mkdir(mode=0o700)
    source, evidence = acquire(job, dest, lambda: None)
    assert evidence["commit_sha"] == FIXTURE_COMMIT and evidence["tree_sha"] == FIXTURE_TREE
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
