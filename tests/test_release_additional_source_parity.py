"""Noncommercial source adapters keep their exact identities and evidence limits."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from nico.provider_neutral_contract import Capability, ProviderKind as EvidenceProvider
from nico.provider_payload_adapters import adapt_offline_source
from nico.provider_platform_contract_v1 import ProviderContractViolation, ProviderKind
from nico.provider_registry_v1 import build_provider, provider_evidence_snapshot
from nico.provider_support_policy_v1 import provider_disclosure
from nico.provider_sync_api import register_provider_sync_routes
from tests.test_provider_adapters_v1 import fixture, tier1_capabilities
from tests.test_provider_sync_api import _runtime


@pytest.mark.parametrize("provider", [ProviderKind.GITEA, ProviderKind.FORGEJO])
def test_fixture_adapter_binds_revision_without_promoting_support(provider):
    revision = "b" * 40
    data = fixture()
    data["repository"]["immutable_revision"] = revision
    data["resolved_revision"] = revision
    adapter = build_provider(provider, {"fixture": data, "capabilities": tier1_capabilities()})
    snapshot = provider_evidence_snapshot(adapter)
    assert snapshot["provider"] == provider.value
    assert snapshot["immutable_revision"] == revision
    with pytest.raises(ProviderContractViolation):
        adapter.resolve_immutable_revision("a" * 40)
    disclosure = provider_disclosure(provider)
    assert disclosure["support_level"] == "fixture_only"
    assert disclosure["client_claim_allowed"] is False


@pytest.mark.parametrize("provider", [
    ProviderKind.AWS_CODECOMMIT, ProviderKind.GERRIT, ProviderKind.PERFORCE, ProviderKind.SUBVERSION,
])
def test_unimplemented_sources_cannot_fall_back_to_a_configured_collector(tmp_path, provider):
    assert provider_disclosure(provider)["support_level"] == "unsupported"
    with pytest.raises(ProviderContractViolation):
        build_provider(provider, {})
    app = FastAPI()
    register_provider_sync_routes(app, runtime=_runtime(tmp_path / "provider.db"))
    response = TestClient(app).post(
        f"/providers/{provider.value}/repositories/owned/project/collect", json={},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "provider_not_supported"


@pytest.mark.parametrize("archive,provider,capabilities", [
    (True, EvidenceProvider.ARCHIVE, {Capability.REPOSITORY}),
    (False, EvidenceProvider.GENERIC_GIT, {Capability.REPOSITORY, Capability.COMMITS, Capability.BRANCHES}),
])
def test_offline_snapshots_keep_only_their_evidence_capabilities(archive, provider, capabilities):
    revision = "a" * 40
    result = adapt_offline_source({
        "filename": "owned", "repository_id": "owned/project", "revision": revision,
        "collected_at": "2026-01-01T00:00:00Z",
    }, archive=archive)
    assert result.warnings == ()
    assert result.envelope.identity.provider == provider
    assert result.envelope.snapshot.revision == revision
    assert result.envelope.access.read_only is True
    assert set(result.envelope.access.capabilities) == capabilities
    assert not result.envelope.ci_runs
