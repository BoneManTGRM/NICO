import asyncio
import json
import sqlite3

from pydantic import ValidationError
import pytest

from nico.self_serve_candidate import issuer_worker as worker
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore


STANDING = {"policy": "ordinary-zero-review-en-es-MX-v2", "commit_source": "accepted_request",
            "recipient_actor_id": 12, "app_id": 56, "installation_id": 34, "repository_id": 78}


@pytest.mark.parametrize("change", [
    {"commit_source": None}, {"commit_source": "HEAD"}, {"commit_sha": "a" * 40},
    {"policy": "ordinary-zero-review-en-es-MX-v1"}, {"installation_id": 0}, {"recipient_actor_id": None},
])
def test_standing_commit_scope_requires_an_explicit_versioned_delegation(change):
    with pytest.raises(ValidationError):
        IssuerPolicy.model_validate(STANDING | change)


def test_installation_scope_is_explicit_and_never_inferred_from_missing_repository():
    v3 = STANDING | {"policy": "ordinary-zero-review-en-es-MX-v3", "repository_id": "accepted_request"}
    for invalid in (STANDING | {"repository_id": "accepted_request"}, v3 | {"repository_id": 78},
                    v3 | {"repository_id": None}, v3 | {"commit_source": None}):
        with pytest.raises(ValidationError):
            IssuerPolicy.model_validate(invalid)


def test_one_standing_delegation_discovers_two_exact_accepted_shas(tmp_path):
    path = tmp_path / "test.sqlite"
    repository = "Owner/PublicFixture"
    ids = ["comprun_5251" + f"{i:028x}" for i in range(7)]
    sha_a, sha_b = "a" * 40, "b" * 40
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE nico_comprehensive_runs(run_id, repository, commit_sha, customer_id, "
                   "project_id, revision, integrity_sha256, status, terminal)")
        db.execute("CREATE TABLE nico_comprehensive_intake_reservations(run_id, status, accepted_commit_sha, payload)")
        db.execute(GRANT_SCHEMA)
        for run_id, commit, overrides in zip(ids, [sha_a, sha_b] + [sha_a] * 5,
                                             [{}, {}, {"actor_id": 13}, {"app_id": 57}, {"installation_id": 35},
                                              {"repository_id": 79}, {"source_commit": sha_b}], strict=True):
            binding = {"actor_id": 12, "app_id": 56, "installation_id": 34, "repository_id": 78,
                       "source_commit": commit, "request_sha256": "sha256:" + "a" * 64, **overrides}
            customer, project = f"github-user-{binding['actor_id']}", f"github-repository-{binding['repository_id']}"
            payload = {"provider": "github", "run_id": run_id, "repository": repository,
                       "customer_id": customer, "project_id": project, "requester_binding": binding}
            db.execute("INSERT INTO nico_comprehensive_runs VALUES (?,?,?,?,?,1,'integrity','review_required',1)",
                       (run_id, repository, commit, customer, project))
            db.execute("INSERT INTO nico_comprehensive_intake_reservations VALUES (?,'accepted',?,?)",
                       (run_id, commit, json.dumps(payload)))
    store = RequesterReportStore(lambda: sqlite3.connect(path), dialect="sqlite")
    delegated = IssuerPolicy.model_validate(STANDING)
    assert [(r["run_id"], r["commit_sha"]) for r in store.candidate_page(delegated, None)["runs"]] == [
        (ids[0], sha_a), (ids[1], sha_b),
    ]
    automatic = IssuerPolicy.model_validate(STANDING | {
        "policy": "ordinary-zero-review-en-es-MX-v3", "repository_id": "accepted_request",
    })
    # No previously accepted request may be silently enrolled.
    assert store.candidate_page(automatic, None)["runs"] == []
    with sqlite3.connect(path) as db:
        for rid, raw in db.execute("SELECT run_id, payload FROM nico_comprehensive_intake_reservations").fetchall():
            if rid == ids[1]:
                continue
            payload = json.loads(raw)
            payload["requester_binding"]["automatic_report"] = True
            db.execute("UPDATE nico_comprehensive_intake_reservations SET payload=? WHERE run_id=?",
                       (json.dumps(payload), rid))
    assert [item["run_id"] for item in store.candidate_page(automatic, None)["runs"]] == [ids[0], ids[5]]
    assert [item["run_id"] for item in store.candidate_page(delegated, None)["runs"]] == [ids[1]]
    exact = {**STANDING, "policy": "ordinary-zero-review-en-es-MX-v1", "commit_sha": sha_b}
    del exact["commit_source"]
    assert [r["run_id"] for r in store.candidate_page(IssuerPolicy.model_validate(exact), None)["runs"]] == [ids[1]]


def test_standing_issuer_refuses_substituted_discovery_commit_before_preparation(monkeypatch):
    policy = IssuerPolicy.model_validate(STANDING)
    candidate = {"run_id": "comprun_5251" + "a" * 28, "repository": "Owner/PublicFixture",
                 "revision": 9, "commit_sha": "a" * 40}

    async def read(client, method, path, *args, **kwargs):
        assert method == "GET" and path.endswith("/inspect")
        return {"recipient_actor_id": policy.recipient_actor_id, "repository": candidate["repository"],
                "commit_sha": "b" * 40, "expected_artifact_identity": {
                    "run_id": candidate["run_id"], "revision": candidate["revision"]}}

    monkeypatch.setattr(worker, "_read", read)
    with pytest.raises(worker._Ineligible):
        asyncio.run(worker._process(None, policy, candidate))
