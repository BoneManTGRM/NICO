from __future__ import annotations

from types import SimpleNamespace

import pytest

from nico.provider_live_clients import _snapshot_manifest_sha256
from nico.provider_neutral_contract import ProviderKind as NeutralProviderKind
from nico.hosted_provider_comprehensive_runtime_v1 import capture_hosted_provider_snapshot
from nico.provider_platform_contract_v1 import ProviderKind


class SharedEvidenceStore:
    def __init__(self, data: dict | None = None) -> None:
        self.data = data if data is not None else {}
        self.audit_events: list[tuple] = []

    def get(self, collection: str, item_id: str):
        return self.data.get((collection, item_id))

    def put(self, collection: str, item_id: str, value: dict):
        self.data[(collection, item_id)] = value
        return value

    def retain_evidence_once(self, item_id: str, value: dict):
        return self.data.setdefault(("evidence_items", item_id), value)

    def audit(self, action: str, payload: dict, *, customer_id: str = "", project_id: str = "") -> None:
        self.audit_events.append((action, payload, customer_id, project_id))


class Collection:
    def __init__(self, revision: str) -> None:
        self.revision = revision
        self.collected_at = "2026-08-23T23:00:00Z"
        self.access_mode = "anonymous_public"
        self.credential_used = False
        self.pagination_complete = True
        self.rate_limit_state = {}
        self.collection_limitations = ()
        self.payload = {
            "instance_url": "https://gitlab.com", "collected_at": self.collected_at,
            "access_mode": self.access_mode, "credential_used": self.credential_used, "pagination_complete": True,
            "revision": revision,
            "project": {"id": "gitlab-repo-1", "name": "repo", "path_with_namespace": "group/repo"},
            "source_tree": [{"path": "src/app.py", "id": "f" * 40, "type": "blob"}],
        }

        self.payload["snapshot_manifest_sha256"] = _snapshot_manifest_sha256(
            NeutralProviderKind.GITLAB, self.payload["project"]["id"], revision, self.payload["source_tree"],
        )

    def adapt(self):
        return SimpleNamespace(
            warnings=(),
            envelope=SimpleNamespace(
                access=SimpleNamespace(read_only=True),
                snapshot=SimpleNamespace(
                    revision=self.revision,
                    source_fingerprint=self.payload["snapshot_manifest_sha256"],
                ),
                identity=SimpleNamespace(
                    repository_id="gitlab-repo-1",
                    instance_url="https://gitlab.com",
                    default_branch="main",
                ),
            ),
        )


class Collector:
    def __init__(self, revision: str) -> None:
        self.revision = revision
        self.calls = 0

    def collect(self, repository_id: str, *, revision: str = ""):
        self.calls += 1
        assert repository_id == "group/repo"
        assert revision == self.revision
        return Collection(self.revision)


class MustNotRunCollector:
    def collect(self, *args, **kwargs):
        raise AssertionError("durable snapshot recovery must not reacquire provider evidence")


def test_provider_snapshot_recovers_idempotently_after_process_restart() -> None:
    revision = "a" * 40
    shared_data: dict = {}
    first_process_store = SharedEvidenceStore(shared_data)
    collector = Collector(revision)
    context = {
        "run_id": "comprun_provider_restart",
        "customer_id": "customer-1",
        "project_id": "project-1",
        "provider_repository": "group/repo",
        "commit_sha": revision,
    }

    first = capture_hosted_provider_snapshot(
        context,
        ProviderKind.GITLAB,
        collector=collector,
        store=first_process_store,
    )
    assert collector.calls == 1
    assert first["status"] == "attached"
    assert first["exact_commit_verified"] is True
    assert first["idempotent_reuse"] is False
    assert first["human_review_required"] is True
    assert first["client_delivery_allowed"] is False

    restarted_process_store = SharedEvidenceStore(shared_data)
    recovered = capture_hosted_provider_snapshot(
        context,
        ProviderKind.GITLAB,
        collector=MustNotRunCollector(),
        store=restarted_process_store,
    )

    assert recovered["snapshot_id"] == first["snapshot_id"]
    assert recovered["commit_sha"] == first["commit_sha"]
    assert recovered["provider"] == first["provider"]
    assert recovered["provider_repository_id"] == first["provider_repository_id"]
    assert recovered["idempotent_reuse"] is True
    assert recovered["human_review_required"] is True
    assert recovered["client_delivery_allowed"] is False


def test_changed_run_identity_does_not_reuse_another_runs_provider_snapshot() -> None:
    revision = "c" * 40
    store = SharedEvidenceStore()
    first_context = {
        "run_id": "comprun_provider_restart_a",
        "customer_id": "customer-1",
        "project_id": "project-1",
        "provider_repository": "group/repo",
        "commit_sha": revision,
    }
    first = capture_hosted_provider_snapshot(
        first_context,
        ProviderKind.GITLAB,
        collector=Collector(revision),
        store=store,
    )

    second_context = dict(first_context, run_id="comprun_provider_restart_b")
    second_collector = Collector(revision)
    second = capture_hosted_provider_snapshot(
        second_context,
        ProviderKind.GITLAB,
        collector=second_collector,
        store=store,
    )

    assert second_collector.calls == 1
    assert second["snapshot_id"] != first["snapshot_id"]
    assert second["idempotent_reuse"] is False


@pytest.mark.parametrize(("updates", "error"), [
    ({"expected_commit_sha": "c" * 40}, "provider_snapshot_revision_mismatch"),
    ({"expected_commit_sha": "c" * 41}, "invalid_explicit_commit_sha"),
    ({"expected_commit_sha": "c" * 40, "commit_sha": "a" * 40}, "provider_snapshot_revision_mismatch"),
    ({"customer_id": "other"}, "provider_collection_snapshot_mismatch"),
    ({"project_id": "other"}, "provider_collection_snapshot_mismatch"),
    ({"provider_access_mode": "authenticated_read_only"}, "provider_snapshot_access_binding_invalid"),
])
def test_cache_rejects_changed_reservation_scope(updates, error):
    store = SharedEvidenceStore()
    ctx = {"run_id": "same-run", "provider_repository": "group/repo", "expected_commit_sha": "a" * 40}
    capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=Collector("a" * 40), store=store)
    with pytest.raises(ValueError, match=error):
        capture_hosted_provider_snapshot({**ctx, **updates}, ProviderKind.GITLAB, collector=MustNotRunCollector(), store=store)


def test_cached_private_collection_cannot_cross_into_public_recovery():
    store = SharedEvidenceStore()
    ctx = {"run_id": "same-run", "provider_repository": "group/repo", "commit_sha": "a" * 40}

    class PrivateCollector(Collector):
        def collect(self, repository_id, *, revision):
            result = super().collect(repository_id, revision=revision)
            result.access_mode = "authenticated_read_only"
            result.credential_used = True
            result.payload.update(access_mode=result.access_mode, credential_used=True)
            return result

    capture_hosted_provider_snapshot({**ctx, "provider_access_mode": "authenticated_read_only"},
                                     ProviderKind.GITLAB, collector=PrivateCollector("a" * 40), store=store)
    for mode in ("auto", "anonymous_public"):
        with pytest.raises(ValueError, match="provider_snapshot_access_binding_invalid"):
            capture_hosted_provider_snapshot({**ctx, "provider_access_mode": mode}, ProviderKind.GITLAB,
                                             collector=MustNotRunCollector(), store=store)


def test_same_revision_collection_from_another_repository_cannot_be_reused():
    store = SharedEvidenceStore()
    ctx = {"run_id": "same-run", "provider_repository": "group/repo", "commit_sha": "a" * 40}
    snapshot = capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=Collector("a" * 40), store=store)
    collection = store.get("evidence_items", snapshot["provider_collection_id"])
    collection["evidence"]["repository_id"] = "a-different-provider-id"
    with pytest.raises(ValueError, match="provider_collection_snapshot_mismatch"):
        capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=MustNotRunCollector(), store=store)


def test_recovery_rejects_a_changed_provider_inventory_with_the_same_revision():
    store = SharedEvidenceStore()
    ctx = {"run_id": "same-run", "provider_repository": "group/repo", "commit_sha": "a" * 40}
    snapshot = capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=Collector("a" * 40), store=store)
    collection = store.get("evidence_items", snapshot["provider_collection_id"])
    collection["evidence"]["payload"]["source_tree"][0]["path"] = "different.py"
    with pytest.raises(ValueError, match="provider_snapshot_manifest_mismatch"):
        capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=MustNotRunCollector(), store=store)


@pytest.mark.parametrize("change", ["locator", "access", "credential", "pagination"])
def test_restart_rejects_contradictions_inside_retained_provider_payload(change):
    store = SharedEvidenceStore()
    ctx = {"run_id": "same-run", "provider_repository": "group/repo", "commit_sha": "a" * 40}
    snapshot = capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=Collector("a"*40), store=store)
    payload = store.get("evidence_items", snapshot["provider_collection_id"])["evidence"]["payload"]
    if change == "locator":
        payload["project"]["path_with_namespace"] = "other/repo"
    else:
        key, value = {"access": ("access_mode", "authenticated_read_only"), "credential": ("credential_used", True),
                      "pagination": ("pagination_complete", False)}[change]
        payload[key] = value
    with pytest.raises(ValueError, match="provider_collection_snapshot_mismatch"):
        capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=MustNotRunCollector(), store=store)


def test_azure_inventory_digest_binds_provider_blob_id():
    row = {"path": "/source.c", "gitObjectType": "blob", "objectId": "1" * 40, "commitId": "a" * 40}
    args = (NeutralProviderKind.AZURE_DEVOPS, "owned-repo", "a" * 40)
    assert _snapshot_manifest_sha256(*args, [row]) != _snapshot_manifest_sha256(*args, [{**row, "objectId": "2"*40}])


def test_interrupted_capture_recovers_retained_revision_before_snapshot_index_is_written():
    class InterruptedStore(SharedEvidenceStore):
        def retain_evidence_once(self, item_id, value):
            if value["filename"] == "provider-repository-snapshot.json":
                raise ConnectionError("interrupted after retaining the collection")
            return super().retain_evidence_once(item_id, value)

    ctx = {"run_id": "interrupted-capture", "provider_repository": "group/repo", "commit_sha": "a" * 40}
    store = InterruptedStore()
    with pytest.raises(ConnectionError):
        capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=Collector(ctx["commit_sha"]), store=store)
    recovered = capture_hosted_provider_snapshot(ctx, ProviderKind.GITLAB, collector=MustNotRunCollector(),
                                                 store=SharedEvidenceStore(store.data))
    assert recovered["commit_sha"] == ctx["commit_sha"]
    assert recovered["idempotent_reuse"] is True
    assert len(store.data) == 2
