from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from nico import comprehensive_api_routes as api_routes
from nico import comprehensive_native_providers as native
from nico import snapshot_scanner_worker as snapshot_worker
from nico.admin_security import require_admin_write
from nico.comprehensive_production_capabilities import PROVIDER_STATE_KEY
from nico.exact_commit_binding import expected_commit_sha
from nico.full_assessment_complexity_evidence import SOURCE_SUFFIXES, collect_complexity_evidence
from nico.hosted_assessment import (
    KNOWN_FILE_PATHS,
    MAX_FILE_BYTES,
    MAX_TEXT_FILES,
    collect_dependencies,
    normalize_repository,
    should_fetch_path,
)
from nico.provider_credentials import (
    CredentialError,
    EnvironmentCredentialResolver,
    SecretValue,
    build_reference,
)
from nico.provider_live_clients import (
    AzureDevOpsClient, BaseProviderClient, BitbucketCloudClient, GitLabClient, ProviderClientError, ProviderCollection, RetryPolicy,
    _bound_repository_metadata, _snapshot_manifest_sha256,
)
from nico.provider_neutral_contract import ProviderAccessMode
from nico.provider_neutral_contract import ProviderKind as NeutralProviderKind
from nico.provider_platform_contract_v1 import ProviderKind
from nico.provider_rollout_control_v1 import ProviderRolloutError, ProviderRolloutRegistry, STATE_KEY as ROLLOUT_STATE_KEY
from nico.repository_snapshot import capture_repository_snapshot, repository_snapshot_id
from nico.source_signal_analysis_v2 import analyze_source_signals
from nico.source_architecture_evidence_v1 import analyze_source_architecture
from nico.repository_profile_coverage_v1 import profile_coverage
from nico.storage import STORE, StorageAdapter

VERSION = "nico.hosted-provider-comprehensive-runtime.v1"
OPERATOR_INTAKE_ROUTE = "/providers/operator/comprehensive-intake"
_PATCH_MARKER = "_nico_hosted_provider_checkout_v1"
_SHA_RE = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_VISUAL_STUDIO_HOST_RE = re.compile(r"^([a-z0-9-]+)\.visualstudio\.com$", re.I)

_HOSTED = {
    ProviderKind.GITHUB,
    ProviderKind.GITLAB,
    ProviderKind.BITBUCKET_CLOUD,
    ProviderKind.AZURE_DEVOPS,
}
_TOKEN_ENV = {
    ProviderKind.GITLAB: "NICO_GITLAB_TOKEN",
    ProviderKind.BITBUCKET_CLOUD: "NICO_BITBUCKET_CLOUD_TOKEN",
    ProviderKind.AZURE_DEVOPS: "NICO_AZURE_DEVOPS_TOKEN",
}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _required(value: Any, field: str) -> str:
    normalized = _text(value)
    if not normalized:
        raise ValueError(f"{field}_required")
    return normalized


def _provider(value: Any) -> ProviderKind:
    token = _text(value).casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "github": ProviderKind.GITHUB,
        "github.com": ProviderKind.GITHUB,
        "gitlab": ProviderKind.GITLAB,
        "gitlab.com": ProviderKind.GITLAB,
        "bitbucket": ProviderKind.BITBUCKET_CLOUD,
        "bitbucket_cloud": ProviderKind.BITBUCKET_CLOUD,
        "bitbucket.org": ProviderKind.BITBUCKET_CLOUD,
        "azure": ProviderKind.AZURE_DEVOPS,
        "azure_devops": ProviderKind.AZURE_DEVOPS,
        "azure_repos": ProviderKind.AZURE_DEVOPS,
        "dev.azure.com": ProviderKind.AZURE_DEVOPS,
    }
    selected = aliases.get(token)
    if selected not in _HOSTED:
        raise ValueError("provider_not_supported")
    return selected


def _access_mode(value: Any) -> ProviderAccessMode:
    normalized = _text(value).casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "": ProviderAccessMode.AUTO,
        "auto": ProviderAccessMode.AUTO,
        "anonymous_public": ProviderAccessMode.ANONYMOUS_PUBLIC,
        "anonymous": ProviderAccessMode.ANONYMOUS_PUBLIC,
        "public": ProviderAccessMode.ANONYMOUS_PUBLIC,
        "authenticated_read_only": ProviderAccessMode.AUTHENTICATED_READ_ONLY,
        "authenticated": ProviderAccessMode.AUTHENTICATED_READ_ONLY,
        "read_only": ProviderAccessMode.AUTHENTICATED_READ_ONLY,
    }
    selected = aliases.get(normalized)
    if selected is None:
        raise ValueError("provider_access_mode_invalid")
    return selected


def assert_no_raw_provider_credentials(payload: Mapping[str, Any]) -> None:
    forbidden = {
        "token",
        "access_token",
        "private_token",
        "password",
        "secret",
        "credential",
        "credentials",
        "authorization",
        "api_key",
    }
    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            for key, nested in value.items():
                if str(key).casefold() in forbidden:
                    raise ValueError("raw_provider_credentials_prohibited")
                visit(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                visit(nested)

    visit(payload)


def _safe_segment(value: Any, error: str = "provider_repository_invalid") -> str:
    normalized = str(value or "").strip()
    if (
        not normalized
        or normalized in {".", ".."}
        or not _SAFE_SEGMENT_RE.fullmatch(normalized)
    ):
        raise ValueError(error)
    return normalized


def _safe_path(value: Any, *, minimum_parts: int = 2) -> str:
    raw = str(value or "").strip()
    if not raw or raw.startswith("/") or raw.endswith("/"):
        raise ValueError("provider_repository_invalid")
    if (
        "://" in raw
        or "\\" in raw
        or "\x00" in raw
        or "\r" in raw
        or "\n" in raw
    ):
        raise ValueError("provider_repository_invalid")
    parts = raw.split("/")
    if len(parts) < minimum_parts:
        raise ValueError("provider_repository_invalid")
    return "/".join(_safe_segment(part) for part in parts)


def _strip_git_suffix(value: str) -> str:
    return value[:-4] if value.lower().endswith(".git") else value


def _absolute_repository_url(value: Any) -> Any:
    raw = str(value or "").strip()
    if not raw.lower().startswith("https://"):
        return None
    parsed = urlparse(raw)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("provider_repository_invalid")
    return parsed


def _path_parts(parsed: Any) -> list[str]:
    return [part.strip() for part in parsed.path.split("/") if part.strip()]


def _normalize_shorthand_repository(
    provider: ProviderKind,
    repository: str,
    *,
    organization: str = "",
    project: str = "",
) -> tuple[ProviderKind, str, str, str]:
    if provider is ProviderKind.GITHUB:
        return provider, normalize_repository(repository), "", ""
    if provider is ProviderKind.GITLAB:
        parts = _safe_path(repository, minimum_parts=2).split("/")
        parts[-1] = _strip_git_suffix(parts[-1])
        return provider, "/".join(parts), "", ""
    if provider is ProviderKind.BITBUCKET_CLOUD:
        path = _safe_path(repository, minimum_parts=2).split("/")
        if len(path) != 2:
            raise ValueError("bitbucket_repository_coordinates_invalid")
        path[-1] = _strip_git_suffix(path[-1])
        return provider, "/".join(path), "", ""
    if provider is ProviderKind.AZURE_DEVOPS:
        repo = _text(repository)
        org = _text(organization)
        project_name = _text(project)
        if "/" in repo:
            parts = _safe_path(repo, minimum_parts=3).split("/")
            if len(parts) != 3:
                raise ValueError("azure_provider_coordinates_invalid")
            org, project_name, repo = parts
        else:
            repo = _safe_path(repo, minimum_parts=1)
            if "/" in repo:
                raise ValueError("azure_repository_name_invalid")
            org = _safe_segment(org, "azure_provider_coordinates_invalid")
            project_name = _safe_segment(
                project_name, "azure_provider_coordinates_invalid"
            )
        return provider, _strip_git_suffix(repo), org, project_name
    raise ValueError("provider_not_supported")


def normalize_submitted_provider_repository(
    repository: Any,
    provider: Any,
    *,
    organization: Any = "",
    project: Any = "",
) -> tuple[ProviderKind, str, str, str]:
    raw_repository = _required(repository, "repository")
    selected_provider = _provider(provider or "github")
    parsed = _absolute_repository_url(raw_repository)
    if parsed is None:
        return _normalize_shorthand_repository(
            selected_provider,
            raw_repository,
            organization=_text(organization),
            project=_text(project),
        )

    host = (parsed.hostname or "").lower().rstrip(".")
    detected_provider = (
        ProviderKind.GITHUB
        if host == "github.com"
        else ProviderKind.GITLAB
        if host == "gitlab.com"
        else ProviderKind.BITBUCKET_CLOUD
        if host == "bitbucket.org"
        else ProviderKind.AZURE_DEVOPS
        if host == "dev.azure.com" or _VISUAL_STUDIO_HOST_RE.fullmatch(host)
        else None
    )
    if detected_provider is None:
        raise ValueError("provider_repository_host_not_supported")
    if selected_provider is not detected_provider:
        raise ValueError("provider_repository_selection_mismatch")

    parts = _path_parts(parsed)
    if selected_provider is ProviderKind.GITHUB:
        if host != "github.com" or len(parts) != 2:
            raise ValueError("github_repository_url_invalid")
        return _normalize_shorthand_repository(
            selected_provider,
            f"{parts[0]}/{_strip_git_suffix(parts[1])}",
        )
    if selected_provider is ProviderKind.GITLAB:
        if host != "gitlab.com" or len(parts) < 2 or "-" in parts:
            raise ValueError("gitlab_repository_url_invalid")
        parts[-1] = _strip_git_suffix(parts[-1])
        return _normalize_shorthand_repository(selected_provider, "/".join(parts))
    if selected_provider is ProviderKind.BITBUCKET_CLOUD:
        if host != "bitbucket.org" or len(parts) != 2:
            raise ValueError("bitbucket_repository_url_invalid")
        return _normalize_shorthand_repository(
            selected_provider,
            f"{parts[0]}/{_strip_git_suffix(parts[1])}",
        )

    if host == "dev.azure.com":
        if len(parts) != 4 or parts[2].lower() != "_git":
            raise ValueError("azure_repository_url_invalid")
        return _normalize_shorthand_repository(
            selected_provider,
            _strip_git_suffix(parts[3]),
            organization=parts[0],
            project=parts[1],
        )
    visual_studio = _VISUAL_STUDIO_HOST_RE.fullmatch(host)
    if not visual_studio or len(parts) != 3 or parts[1].lower() != "_git":
        raise ValueError("azure_repository_url_invalid")
    return _normalize_shorthand_repository(
        selected_provider,
        _strip_git_suffix(parts[2]),
        organization=visual_studio.group(1),
        project=parts[0],
    )


def canonical_repository_label(
    provider: ProviderKind,
    repository: str,
    *,
    organization: str = "",
    project: str = "",
) -> str:
    if provider is ProviderKind.GITHUB:
        return normalize_repository(repository)
    if provider is ProviderKind.GITLAB:
        return "gitlab.com/" + _safe_path(repository)
    if provider is ProviderKind.BITBUCKET_CLOUD:
        path = _safe_path(repository, minimum_parts=2)
        if len(path.split("/")) != 2:
            raise ValueError("bitbucket_repository_coordinates_invalid")
        return "bitbucket.org/" + path
    if provider is ProviderKind.AZURE_DEVOPS:
        org = _safe_segment(
            _required(organization, "provider_organization"),
            "azure_provider_coordinates_invalid",
        )
        project_name = _safe_segment(
            _required(project, "provider_project"),
            "azure_provider_coordinates_invalid",
        )
        repo = _safe_path(repository, minimum_parts=1)
        if "/" in repo:
            raise ValueError("azure_repository_name_invalid")
        return f"dev.azure.com/{org}/{project_name}/_git/{repo}"
    raise ValueError("provider_not_supported")


def _hosted_url(value: str, *, host: str, default: str) -> str:
    raw = _text(value) or default
    parsed = urlparse(raw)
    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ValueError("hosted_provider_instance_invalid") from exc
    if parsed.scheme != "https" or (parsed.hostname or "").casefold() != host:
        raise ValueError("hosted_provider_instance_invalid")
    if (
        parsed.username
        or parsed.password
        or explicit_port is not None
        or parsed.path not in {"", "/"}
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("hosted_provider_instance_invalid")
    return f"https://{host}"


def _credential(
    provider: NeutralProviderKind,
    *,
    env_var: str,
    scheme: str,
    key_id: str,
    host: str,
    scopes: tuple[str, ...],
    environ: Mapping[str, str] | None = None,
    required: bool = False,
    resolve_optional: bool = True,
):
    reference = build_reference(
        provider=provider,
        env_var=env_var,
        scheme=scheme,
        key_id=key_id,
        allowed_hosts=(host,),
        scopes=scopes,
    )
    resolver = EnvironmentCredentialResolver(environ)
    credential = (
        resolver.resolve(reference)
        if required
        else resolver.resolve_optional(reference)
        if resolve_optional
        else None
    )
    return reference, credential


def build_hosted_provider_client(
    provider: ProviderKind,
    context: Mapping[str, Any],
    *,
    environ: Mapping[str, str] | None = None,
):
    selected = os.environ if environ is None else environ
    access_mode = _access_mode(context.get("provider_access_mode"))
    optional_fallback_authorized = (
        access_mode is ProviderAccessMode.AUTO
        and context.get("provider_credential_fallback_authorized") is True
    )
    activity_callback = context.get("_provider_activity_callback")
    if activity_callback is not None and not callable(activity_callback):
        raise ValueError("provider_activity_callback_invalid")
    policy = RetryPolicy(max_attempts=4, base_delay_seconds=0.25, max_delay_seconds=5, timeout_seconds=45, max_pages=200)
    if provider is ProviderKind.GITLAB:
        instance = _hosted_url(str(selected.get("NICO_GITLAB_URL") or ""), host="gitlab.com", default="https://gitlab.com")
        reference, credential = _credential(
            NeutralProviderKind.GITLAB,
            env_var="NICO_GITLAB_TOKEN",
            scheme="private_token",
            key_id="comprehensive-gitlab",
            host="gitlab.com",
            scopes=("read_api", "read_repository"),
            environ=selected,
            required=access_mode is ProviderAccessMode.AUTHENTICATED_READ_ONLY,
            resolve_optional=optional_fallback_authorized,
        )
        return GitLabClient(
            instance_url=instance,
            credential=credential,
            credential_reference=reference,
            access_mode=access_mode,
            retry_policy=policy,
            activity_callback=activity_callback,
        )
    if provider is ProviderKind.BITBUCKET_CLOUD:
        instance = _hosted_url(str(selected.get("NICO_BITBUCKET_CLOUD_URL") or ""), host="api.bitbucket.org", default="https://api.bitbucket.org")
        reference, credential = _credential(
            NeutralProviderKind.BITBUCKET,
            env_var="NICO_BITBUCKET_CLOUD_TOKEN",
            scheme="bearer",
            key_id="comprehensive-bitbucket-cloud",
            host="api.bitbucket.org",
            scopes=("repository:read", "pullrequest:read", "pipeline:read"),
            environ=selected,
            required=access_mode is ProviderAccessMode.AUTHENTICATED_READ_ONLY,
            resolve_optional=optional_fallback_authorized,
        )
        return BitbucketCloudClient(
            instance_url=instance,
            credential=credential,
            credential_reference=reference,
            access_mode=access_mode,
            retry_policy=policy,
            activity_callback=activity_callback,
        )
    if provider is ProviderKind.AZURE_DEVOPS:
        instance = _hosted_url(str(selected.get("NICO_AZURE_DEVOPS_URL") or ""), host="dev.azure.com", default="https://dev.azure.com")
        organization = _required(context.get("provider_organization") or selected.get("NICO_AZURE_DEVOPS_ORGANIZATION"), "provider_organization")
        project = _required(context.get("provider_project") or selected.get("NICO_AZURE_DEVOPS_PROJECT"), "provider_project")
        reference, credential = _credential(
            NeutralProviderKind.AZURE_DEVOPS,
            env_var="NICO_AZURE_DEVOPS_TOKEN",
            scheme="basic_token",
            key_id="comprehensive-azure-devops",
            host="dev.azure.com",
            scopes=("vso.code", "vso.build", "vso.work"),
            environ=selected,
            required=access_mode is ProviderAccessMode.AUTHENTICATED_READ_ONLY,
            resolve_optional=optional_fallback_authorized,
        )
        return AzureDevOpsClient(
            instance_url=instance,
            organization=organization,
            project=project,
            credential=credential,
            credential_reference=reference,
            access_mode=access_mode,
            retry_policy=policy,
            activity_callback=activity_callback,
        )
    raise ValueError("hosted_provider_client_not_required")


def _collection_id(run_id: str, provider: ProviderKind, repository: str) -> str:
    digest = hashlib.sha256(f"{VERSION}|{run_id}|{provider.value}|{repository}".encode()).hexdigest()[:24]
    return f"evidence_provider_collection_{digest}"


def _evidence_id(prefix: str, run_id: str, repository: str, snapshot_id: str) -> str:
    digest = hashlib.sha256(f"{prefix}|{run_id}|{repository}|{snapshot_id}".encode()).hexdigest()[:20]
    return f"evidence_{prefix}_{digest}"


def _json_safe(value: Any) -> Any:
    if hasattr(value, "value"):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def requested_provider_revision(payload: Mapping[str, Any], provider: ProviderKind) -> str:
    """Keep explicit immutable locators through public admission, recovery and collection."""
    revisions = set()
    for field in ("expected_commit_sha", "commit_sha", "snapshot_commit_sha"):
        raw = payload.get(field)
        if raw is None or raw == "":
            continue
        if not isinstance(raw, str) or not _SHA_RE.fullmatch(raw.strip()):
            raise ValueError("invalid_explicit_commit_sha")
        revision = raw.strip().lower()
        if provider is ProviderKind.GITHUB and len(revision) != 40:
            raise ValueError("invalid_explicit_commit_sha")
        revisions.add(revision)
    marker = expected_commit_sha({"authorized_by": payload.get("authorized_by")})
    if marker:
        revisions.add(marker)
    if len(revisions) > 1:
        raise ValueError("provider_snapshot_revision_mismatch")
    return next(iter(revisions), "")


def _require_snapshot_access(context: Mapping[str, Any], actual_mode: str, credential_used: bool) -> None:
    requested = _access_mode(context.get("provider_access_mode"))
    if "provider_credential_used" in context and credential_used is not context["provider_credential_used"]:
        raise ValueError("provider_snapshot_access_binding_invalid")
    if actual_mode == ProviderAccessMode.ANONYMOUS_PUBLIC.value and credential_used is False:
        if requested is not ProviderAccessMode.AUTHENTICATED_READ_ONLY:
            return
    if actual_mode == ProviderAccessMode.AUTHENTICATED_READ_ONLY.value and credential_used is True:
        if requested is ProviderAccessMode.AUTHENTICATED_READ_ONLY or (
            requested is ProviderAccessMode.AUTO and context.get("provider_credential_fallback_authorized") is True
        ):
            return
    raise ValueError("provider_snapshot_access_binding_invalid")


def _require_provider_manifest(provider, repository_id, revision, fingerprint, payload, *,
                               locator, project, access_mode, credential_used, pagination_complete):
    """Recompute the provider inventory fingerprint for the pinned repository and commit."""
    repository_field, id_field = {
        ProviderKind.GITLAB: ("project", "id"),
        ProviderKind.BITBUCKET_CLOUD: ("repository", "uuid"),
        ProviderKind.AZURE_DEVOPS: ("repository", "id"),
    }[provider]
    record = payload.get(repository_field)
    inventory = payload.get("source_tree")
    if (not isinstance(record, Mapping) or not repository_id or _text(record.get(id_field)) != repository_id
            or payload.get("revision") != revision or not isinstance(inventory, list) or not inventory
            or any(not isinstance(entry, Mapping) for entry in inventory)):
        raise ValueError("provider_collection_snapshot_mismatch")
    kind = NeutralProviderKind.BITBUCKET if provider is ProviderKind.BITBUCKET_CLOUD else NeutralProviderKind(provider.value)
    try:
        BaseProviderClient._require_source_tree(inventory)
        observed = _bound_repository_metadata(kind, locator, record, project=project)
    except ProviderClientError as exc:
        raise ValueError("provider_collection_snapshot_mismatch") from exc
    if (observed != repository_id or payload.get("access_mode") != access_mode
            or payload.get("credential_used") is not credential_used or not isinstance(credential_used, bool)
            or access_mode != ("authenticated_read_only" if credential_used else "anonymous_public")
            or not isinstance(pagination_complete, bool) or payload.get("pagination_complete") is not pagination_complete):
        raise ValueError("provider_collection_snapshot_mismatch")
    calculated = _snapshot_manifest_sha256(kind, repository_id, revision, inventory)
    if fingerprint != calculated or payload.get("snapshot_manifest_sha256") != calculated:
        raise ValueError("provider_snapshot_manifest_mismatch")


def capture_hosted_provider_snapshot(
    context: Mapping[str, Any],
    provider: ProviderKind,
    *,
    collector: Any | None = None,
    store: StorageAdapter | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    if provider not in {ProviderKind.GITLAB, ProviderKind.BITBUCKET_CLOUD, ProviderKind.AZURE_DEVOPS}:
        raise ValueError("hosted_provider_snapshot_requires_non_github_provider")
    active_store = store or STORE
    run_id = _required(context.get("run_id"), "run_id")
    provider_repository = _required(context.get("provider_repository") or context.get("repository"), "repository")
    organization = _text(context.get("provider_organization"))
    project = _text(context.get("provider_project"))
    repository = canonical_repository_label(provider, provider_repository, organization=organization, project=project)
    snapshot_id = repository_snapshot_id(run_id, repository)
    expected = requested_provider_revision(context, provider)
    collection_id = _collection_id(run_id, provider, repository)
    existing = active_store.get("evidence_items", snapshot_id)
    prior = existing.get("evidence") if isinstance(existing, dict) and isinstance(existing.get("evidence"), dict) else None
    if existing is not None:
        if not prior or prior.get("status") != "attached":
            raise ValueError("provider_collection_snapshot_mismatch")
        binding = {
            "snapshot_id": snapshot_id, "run_id": run_id, "provider": provider.value,
            "repository": repository, "provider_repository": provider_repository,
            "provider_organization": organization, "provider_project": project,
            "customer_id": _text(context.get("customer_id")) or "default_customer",
            "project_id": _text(context.get("project_id")) or "default_project",
        }
        if any(prior.get(key) != value for key, value in binding.items()):
            raise ValueError("provider_collection_snapshot_mismatch")
        revision = _text(prior.get("commit_sha")).lower()
        if not _SHA_RE.fullmatch(revision) or prior.get("exact_commit_verified") is not True or (expected and expected != revision):
            raise ValueError("provider_snapshot_revision_mismatch")
        _require_snapshot_access(context, prior.get("access_mode"), prior.get("credential_used"))
        _load_collection(prior, active_store)
        return {**prior, "idempotent_reuse": True}

    # The collection is the first durable record and pins the revision even if
    # the process stopped before publishing its snapshot index.
    retained = active_store.get("evidence_items", collection_id)
    owned = retained is None and collector is None
    client = None
    try:
        if retained is None:
            client = collector or build_hosted_provider_client(provider, context, environ=environ)
            collection = client.collect(provider_repository, revision=expected)
            binding_source = "explicit_request" if expected else "provider_default_branch_resolved_once"
        else:
            envelope_data = retained.get("evidence") or {}
            raw = envelope_data.get("payload")
            if not isinstance(raw, Mapping) or not _text(envelope_data.get("collected_at")):
                raise ValueError("provider_collection_payload_missing")
            # Records written before the capture-origin field existed still
            # have an exact native revision, inventory and access mode.
            binding_source = envelope_data.get("commit_binding_source") or "recovered_provider_capture"
            kind = NeutralProviderKind.BITBUCKET if provider is ProviderKind.BITBUCKET_CLOUD else NeutralProviderKind(provider.value)
            collection = ProviderCollection(
                provider=kind, repository_id=_text(envelope_data.get("repository_id")), revision=_text(envelope_data.get("revision")),
                payload=raw, collected_at=envelope_data["collected_at"], pages_fetched=0, requests_made=0,
                pagination_complete=raw.get("pagination_complete"), rate_limit_state=raw.get("rate_limit_state"),
                collection_limitations=tuple(raw.get("collection_limitations") or ()),
                access_mode=envelope_data.get("access_mode"), credential_used=envelope_data.get("credential_used"),
            )
        adapted = collection.adapt()
        if adapted.warnings:
            raise ValueError("provider_canonical_evidence_invalid:" + ",".join(adapted.warnings))
        envelope = adapted.envelope
        if envelope.access.read_only is not True:
            raise ValueError("provider_access_must_be_read_only")
        commit_sha = _text(envelope.snapshot.revision).casefold()
        if not commit_sha or not _SHA_RE.fullmatch(commit_sha):
            raise ValueError("provider_snapshot_revision_invalid")
        if expected and commit_sha != expected:
            raise ValueError("provider_snapshot_revision_mismatch")
        _require_snapshot_access(context, collection.access_mode, collection.credential_used)
        safe_payload = _json_safe(collection.payload)
        source_fingerprint = _text(envelope.snapshot.source_fingerprint)
        _require_provider_manifest(provider, _text(envelope.identity.repository_id), commit_sha, source_fingerprint,
                                   safe_payload, locator=provider_repository, project=project,
                                   access_mode=collection.access_mode, credential_used=collection.credential_used,
                                   pagination_complete=collection.pagination_complete)
        if owned and client.credential is not None:
            secret = client.credential.secret.reveal()
            if secret and secret in json.dumps(safe_payload, sort_keys=True, default=str):
                raise ValueError("provider_credential_leaked_into_collection")
        collection_record = {
            "evidence_id": collection_id,
            "customer_id": _text(context.get("customer_id")) or "default_customer",
            "project_id": _text(context.get("project_id")) or "default_project",
            "run_id": run_id,
            "filename": f"{provider.value}-provider-collection.json",
            "content_type": "application/json",
            "source": f"{provider.value}_api_read_only",
            "repository": repository,
            "evidence": {
                "artifact_schema": VERSION,
                "provider": provider.value,
                "repository": repository,
                "provider_repository": provider_repository,
                "repository_id": envelope.identity.repository_id,
                "revision": commit_sha,
                "commit_binding_source": binding_source,
                "collected_at": collection.collected_at,
                "payload": safe_payload,
                "warnings": [],
                "read_only": True,
                "access_mode": collection.access_mode,
                "credential_used": collection.credential_used,
                "human_review_required": True,
                "client_delivery_allowed": False,
            },
        }
        snapshot = {
            "artifact_schema": VERSION,
            "status": "attached",
            "snapshot_id": snapshot_id,
            "run_id": run_id,
            "repository": repository,
            "provider": provider.value,
            "provider_instance": _text(envelope.identity.instance_url),
            "provider_repository": provider_repository,
            "provider_repository_id": _text(envelope.identity.repository_id),
            "provider_collection_id": collection_id,
            "provider_source_fingerprint": source_fingerprint,
            "access_mode": collection.access_mode,
            "credential_used": collection.credential_used,
            "provider_access_mode": collection.access_mode,
            "provider_credential_used": collection.credential_used,
            "required_source_evidence_complete": True,
            "provider_capability_states": list(safe_payload.get("capability_status") or []),
            "pagination_complete": collection.pagination_complete,
            "provider_rate_limit_state": dict(collection.rate_limit_state or {}),
            "provider_collection_limitations": list(collection.collection_limitations),
            "customer_id": _text(context.get("customer_id")) or "default_customer",
            "project_id": _text(context.get("project_id")) or "default_project",
            "default_branch": _text(envelope.identity.default_branch),
            "requested_ref": expected or commit_sha,
            "expected_commit_sha": expected or commit_sha,
            "commit_binding_source": binding_source,
            "exact_commit_verified": True,
            "commit_sha": commit_sha,
            "tree_sha": source_fingerprint,
            "tree_identity_type": "provider_snapshot_manifest_sha256",
            "source": f"{provider.value}_api_read_only",
            "commit_capture_method": f"{provider.value}_api_exact_revision",
            "repository_visibility": "public" if not collection.credential_used else "authorized_provider_scope",
            "provider_organization": organization,
            "provider_project": project,
            "captured_at": collection.collected_at,
            "idempotent_reuse": False,
            "human_review_required": True,
            "client_delivery_allowed": False,
            "guardrail": "All repository evidence and scanners for this run must remain bound to this exact provider, repository identity, and immutable revision.",
        }
        if retained is None:
            winner = active_store.retain_evidence_once(collection_id, collection_record)
            if winner.get("evidence") != collection_record["evidence"]:
                return capture_hosted_provider_snapshot(context, provider, store=active_store)
        _load_collection(snapshot, active_store)
        persisted = active_store.retain_evidence_once(
            snapshot_id,
            {
                "evidence_id": snapshot_id,
                "customer_id": snapshot["customer_id"],
                "project_id": snapshot["project_id"],
                "run_id": run_id,
                "filename": "provider-repository-snapshot.json",
                "content_type": "application/json",
                "source": snapshot["source"],
                "repository": repository,
                "evidence": snapshot,
            },
        )
        if persisted.get("evidence") != snapshot:
            return capture_hosted_provider_snapshot(context, provider, store=active_store)
        active_store.audit(
            "assessment.provider_repository_snapshot_captured",
            {
                "snapshot_id": snapshot_id,
                "run_id": run_id,
                "provider": provider.value,
                "repository": repository,
                "provider_repository_id": snapshot["provider_repository_id"],
                "commit_sha": commit_sha,
                "source_fingerprint": source_fingerprint,
            },
            customer_id=snapshot["customer_id"],
            project_id=snapshot["project_id"],
        )
        return {**snapshot, "idempotent_reuse": retained is not None}
    finally:
        if owned and client is not None:
            client.close()


def _load_collection(snapshot: Mapping[str, Any], store: StorageAdapter) -> Mapping[str, Any]:
    collection_id = _required(snapshot.get("provider_collection_id"), "provider_collection_id")
    record = store.get("evidence_items", collection_id)
    evidence = record.get("evidence") if isinstance(record, Mapping) and isinstance(record.get("evidence"), Mapping) else {}
    provider = ProviderKind(_required(snapshot.get("provider"), "provider"))
    expected_id = _collection_id(_required(snapshot.get("run_id"), "run_id"), provider, _required(snapshot.get("repository"), "repository"))
    if collection_id != expected_id or not isinstance(record, Mapping) or record.get("evidence_id") != expected_id:
        raise ValueError("provider_collection_snapshot_mismatch")
    if any(record.get(key) != snapshot.get(key) for key in ("run_id", "customer_id", "project_id", "repository")):
        raise ValueError("provider_collection_snapshot_mismatch")
    if (evidence.get("read_only") is not True or snapshot.get("required_source_evidence_complete") is not True
            or snapshot.get("provider_access_mode") != snapshot.get("access_mode")
            or snapshot.get("provider_credential_used") is not snapshot.get("credential_used")
            or snapshot.get("repository_visibility") != ("authorized_provider_scope" if snapshot.get("credential_used") else "public")
            or any(evidence.get(key) != snapshot.get(key) for key in ("provider", "repository", "provider_repository", "access_mode"))
            or evidence.get("credential_used") is not snapshot.get("credential_used")
            or _required(evidence.get("repository_id"), "provider_repository_id") != snapshot.get("provider_repository_id")
            or _text(evidence.get("revision")).casefold() != _text(snapshot.get("commit_sha")).casefold()):
        raise ValueError("provider_collection_snapshot_mismatch")
    payload = evidence.get("payload")
    if not isinstance(payload, Mapping):
        raise ValueError("provider_collection_payload_missing")
    if (not evidence.get("collected_at") or snapshot.get("captured_at") != evidence.get("collected_at")
            or payload.get("collected_at") != evidence.get("collected_at")
            or not snapshot.get("provider_instance") or payload.get("instance_url") != snapshot.get("provider_instance")):
        raise ValueError("provider_collection_snapshot_mismatch")
    if snapshot.get("tree_sha") != snapshot.get("provider_source_fingerprint"):
        raise ValueError("provider_snapshot_manifest_mismatch")
    _require_provider_manifest(provider, snapshot["provider_repository_id"], snapshot["commit_sha"], snapshot["tree_sha"],
                               payload, locator=snapshot["provider_repository"], project=snapshot.get("provider_project"),
                               access_mode=snapshot["access_mode"], credential_used=snapshot["credential_used"],
                               pagination_complete=snapshot.get("pagination_complete"))
    return payload


def _clone_spec(repository: str) -> tuple[ProviderKind, str, str, str] | None:
    label = str(repository or "").strip()
    if not label:
        return None
    if (
        label.startswith("/")
        or label.endswith("/")
        or "://" in label
        or "\\" in label
        or "\x00" in label
        or "\r" in label
        or "\n" in label
    ):
        raise ValueError("provider_repository_label_invalid")
    parts = label.split("/")
    host = parts[0].casefold()

    if host == "gitlab.com":
        path = _safe_path("/".join(parts[1:]))
        return (
            ProviderKind.GITLAB,
            f"https://gitlab.com/{path}.git",
            "oauth2",
            _TOKEN_ENV[ProviderKind.GITLAB],
        )

    if host == "bitbucket.org":
        if len(parts) != 3:
            raise ValueError("bitbucket_repository_label_invalid")
        workspace = _safe_segment(parts[1], "bitbucket_repository_label_invalid")
        repo = _safe_segment(parts[2], "bitbucket_repository_label_invalid")
        return (
            ProviderKind.BITBUCKET_CLOUD,
            f"https://bitbucket.org/{workspace}/{repo}.git",
            "x-token-auth",
            _TOKEN_ENV[ProviderKind.BITBUCKET_CLOUD],
        )

    if host == "dev.azure.com":
        if len(parts) != 5 or parts[3] != "_git":
            raise ValueError("azure_repository_label_invalid")
        organization = _safe_segment(parts[1], "azure_repository_label_invalid")
        project = _safe_segment(parts[2], "azure_repository_label_invalid")
        repo = _safe_segment(parts[4], "azure_repository_label_invalid")
        return (
            ProviderKind.AZURE_DEVOPS,
            f"https://dev.azure.com/{organization}/{project}/_git/{repo}",
            "nico",
            _TOKEN_ENV[ProviderKind.AZURE_DEVOPS],
        )

    return None


def _git_run(command: list[str], *, cwd: Path | None, env: Mapping[str, str], timeout: int = 90, runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> subprocess.CompletedProcess[str]:
    return runner(command, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout, check=False, shell=False, env=dict(env))


def checkout_hosted_provider_snapshot(
    repository: str,
    commit_sha: str,
    workspace: Path,
    env: Mapping[str, str],
    *,
    access_mode: str | None = None,
    credential_used: bool | None = None,
    environ: Mapping[str, str] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[Path | None, str, list[str]]:
    spec = _clone_spec(repository)
    if spec is None:
        return None, "", ["hosted_provider_checkout_not_applicable"]
    provider, clone_url, username, token_env = spec
    if shutil.which("git") is None:
        return None, "", ["git is unavailable in this worker image; provider snapshot checkout was skipped."]
    if not _SHA_RE.fullmatch(str(commit_sha or "")):
        return None, "", ["A valid full provider snapshot revision is required before scanner execution."]
    try:
        selected_mode = _access_mode(access_mode)
    except ValueError:
        return None, "", ["provider_snapshot_access_binding_invalid"]
    if (
        selected_mode is ProviderAccessMode.AUTO
        or not isinstance(credential_used, bool)
        or credential_used is not (selected_mode is ProviderAccessMode.AUTHENTICATED_READ_ONLY)
    ):
        return None, "", ["provider_snapshot_access_binding_invalid"]

    git_env = dict(env)
    for key in (
        token_env,
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "NICO_GIT_AUTH_USERNAME",
        "NICO_GIT_AUTH_PASSWORD",
    ):
        git_env.pop(key, None)
    git_env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    if selected_mode is ProviderAccessMode.AUTHENTICATED_READ_ONLY:
        selected = os.environ if environ is None else environ
        try:
            secret = SecretValue(str(selected.get(token_env) or "")).reveal()
        except CredentialError:
            return None, "", [f"{provider.value} read-only credential is not safely configured for exact snapshot checkout."]
        askpass = workspace / "nico-provider-git-askpass.sh"
        askpass.write_text(
            "#!/bin/sh\ncase \"$1\" in\n  *Username*) printf '%s\\n' \"$NICO_GIT_AUTH_USERNAME\" ;;\n  *) printf '%s\\n' \"$NICO_GIT_AUTH_PASSWORD\" ;;\nesac\n",
            encoding="utf-8",
        )
        askpass.chmod(0o700)
        git_env.update(
            {
                "GIT_ASKPASS": str(askpass),
                "NICO_GIT_AUTH_USERNAME": username,
                "NICO_GIT_AUTH_PASSWORD": secret,
            }
        )

    def git_command(*arguments: str) -> list[str]:
        return [
            "git",
            "-c",
            "credential.helper=",
            "-c",
            "http.extraHeader=",
            "-c",
            "http.followRedirects=false",
            *arguments,
        ]

    repo_path = workspace / "repo"
    # Fetch only the authorized immutable commit and its complete ancestry. A
    # shallow/partial clone makes history scanners silently lose coverage.
    clone = _git_run(git_command("init", str(repo_path)), cwd=None, env=git_env, runner=runner)
    if clone.returncode != 0:
        return None, "", [f"{provider.value} snapshot-bound git clone failed safely."]
    fetch = _git_run(git_command("fetch", "--no-tags", clone_url, commit_sha), cwd=repo_path, env=git_env, timeout=300, runner=runner)
    if fetch.returncode != 0:
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, "", [f"{provider.value} exact snapshot revision could not be fetched."]
    checkout = _git_run(git_command("checkout", "--detach", commit_sha), cwd=repo_path, env=git_env, runner=runner)
    if checkout.returncode != 0:
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, "", [f"{provider.value} exact snapshot revision could not be checked out."]
    resolved = _git_run(git_command("rev-parse", "HEAD"), cwd=repo_path, env=git_env, timeout=30, runner=runner)
    actual = (resolved.stdout or "").strip().casefold()
    if resolved.returncode != 0 or actual != commit_sha.casefold():
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, actual, ["Provider scanner checkout did not match the immutable assessment revision."]
    history = _git_run(git_command("rev-parse", "--is-shallow-repository"), cwd=repo_path, env=git_env, timeout=30, runner=runner)
    if history.returncode != 0 or (history.stdout or "").strip().casefold() != "false":
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, actual, ["Provider checkout did not establish complete exact-commit ancestry."]
    from nico import scanner_worker as scanner_base

    size_observation = scanner_base.repository_size_observation(repo_path)
    if size_observation['exceeded_limits'] or not size_observation['inventory_complete']:
        shutil.rmtree(repo_path, ignore_errors=True)
        from nico.snapshot_scanner_worker import RepositoryExecutionLimit
        population = next(iter(size_observation['exceeded_limits']), 'source')
        raise RepositoryExecutionLimit(actual, size_observation[population + '_bytes'],
            size_observation[population + '_byte_limit'], size_observation=size_observation)
    return repo_path, actual, []


def _profile_checkout(repo_path: Path) -> dict[str, Any]:
    # Enumerate before any dependency preparation. Preserve the existing read
    # limits and make incomplete traversal/stat/read observations explicit.
    import os
    from nico.full_source_archive_profile_v1 import _eligible

    tree_paths: list[str] = []
    sizes: dict[str, int] = {}
    root_items: set[str] = set()
    unavailable: list[str] = []
    unavailable_paths: list[str] = []
    inventory_errors: list[str] = []

    def walk_error(error: OSError) -> None:
        inventory_errors.append(type(error).__name__)
        if error.filename:
            try:
                relative = Path(error.filename).relative_to(repo_path).as_posix()
            except ValueError:
                return
            unavailable_paths.append(relative)
            unavailable.append(f"Exact provider snapshot directory {relative} could not be inventoried.")

    for directory, directories, names in os.walk(repo_path, onerror=walk_error, followlinks=False):
        directories[:] = sorted(name for name in directories if name != ".git")
        for name in directories:
            item = Path(directory) / name
            if item.is_symlink():
                relative = item.relative_to(repo_path).as_posix()
                tree_paths.append(relative)
                root_items.add(relative.split("/", 1)[0])
                unavailable_paths.append(relative)
                unavailable.append(f"Exact provider snapshot symlink {relative} was not dereferenced.")
        for name in sorted(names):
            item = Path(directory) / name
            relative = item.relative_to(repo_path).as_posix()
            if relative == ".git":
                continue
            tree_paths.append(relative)
            root_items.add(relative.split("/", 1)[0])
            if item.is_symlink():
                unavailable_paths.append(relative)
                unavailable.append(f"Exact provider snapshot symlink {relative} was not dereferenced.")
                continue
            try:
                sizes[relative] = item.stat().st_size
            except OSError:
                unavailable_paths.append(relative)
                unavailable.append(f"Exact provider snapshot file {relative} size was unavailable.")
    candidates = [path for path in KNOWN_FILE_PATHS if path in sizes]
    candidates.extend(
        path for path in sorted(sizes)
        if path not in candidates and (
            should_fetch_path(path, sizes[path])
            or (_eligible(path) and sizes[path] <= MAX_FILE_BYTES)
        )
    )
    files: dict[str, str] = {}
    for path in candidates[:MAX_TEXT_FILES]:
        if sizes.get(path, 0) > MAX_FILE_BYTES:
            continue
        try:
            # Bound bytes at the actual read, including a concurrently changed
            # file. Never credit a truncated file as the full observed input.
            with (repo_path / path).open("rb") as handle:
                raw = handle.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError("file_size_changed")
            files[path] = raw.decode("utf-8", errors="replace")
        except (OSError, ValueError):
            unavailable_paths.append(path)
            unavailable.append(f"Exact provider snapshot file {path} could not be read within the profile limits.")
    if inventory_errors:
        unavailable.append("Exact provider snapshot traversal was incomplete: " + ", ".join(sorted(set(inventory_errors))))
    return {
        "files": files, "tree_paths": sorted(tree_paths), "root_items": sorted(root_items),
        "unavailable": sorted(set(unavailable)), "unavailable_paths": sorted(set(unavailable_paths)),
        "size_excluded_paths": sorted(path for path, size in sizes.items() if size > MAX_FILE_BYTES),
        "tree_collection_succeeded": not inventory_errors, "tree_truncated": False,
    }


def _workflow_paths(provider: str, paths: list[str]) -> list[str]:
    if provider == ProviderKind.GITLAB.value:
        return [path for path in paths if path == ".gitlab-ci.yml" or (path.startswith(".gitlab/") and path.endswith((".yml", ".yaml")))]
    if provider == ProviderKind.BITBUCKET_CLOUD.value:
        return [path for path in paths if path == "bitbucket-pipelines.yml"]
    if provider == ProviderKind.AZURE_DEVOPS.value:
        return [path for path in paths if path.casefold().endswith(("azure-pipelines.yml", "azure-pipelines.yaml")) or path.startswith(".azuredevops/")]
    return []


def _state_success(value: Any) -> bool:
    return _text(value).casefold() in {"success", "succeeded", "successful", "passed", "completed"}


def _state_failure(value: Any) -> bool:
    return _text(value).casefold() in {"failure", "failed", "error", "canceled", "cancelled", "timed_out", "partially_succeeded"}


def _adapt_payload(provider: str, payload: Mapping[str, Any]):
    from nico.provider_payload_adapters import adapt_azure_devops_payload, adapt_bitbucket_payload, adapt_gitlab_payload

    if provider == ProviderKind.GITLAB.value:
        return adapt_gitlab_payload(payload)
    if provider == ProviderKind.BITBUCKET_CLOUD.value:
        return adapt_bitbucket_payload(payload)
    if provider == ProviderKind.AZURE_DEVOPS.value:
        return adapt_azure_devops_payload(payload)
    raise ValueError("provider_payload_adapter_missing")


def _persist_evidence(bundle: Mapping[str, Any], store: StorageAdapter, filename: str) -> None:
    store.put(
        "evidence_items",
        str(bundle["evidence_id"]),
        {
            "evidence_id": bundle["evidence_id"],
            "customer_id": bundle.get("customer_id") or "default_customer",
            "project_id": bundle.get("project_id") or "default_project",
            "run_id": bundle.get("run_id") or "",
            "filename": filename,
            "content_type": "application/json",
            "source": bundle.get("source") or "provider_snapshot_bound_read_only",
            "repository": bundle.get("repository") or "",
            "evidence": dict(bundle),
        },
    )


def _provider_access_report_evidence(
    context: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    repository_evidence: Mapping[str, Any],
) -> list[str]:
    """Author safe, localized report lines from the frozen provider-access snapshot."""

    spanish = _text(context.get("report_language")).casefold().replace("_", "-").startswith("es")
    provider = {
        "github": "GitHub",
        "gitlab": "GitLab",
        "bitbucket": "Bitbucket Cloud",
        "bitbucket_cloud": "Bitbucket Cloud",
        "azure_devops": "Azure DevOps",
    }.get(_text(snapshot.get("provider")), _text(snapshot.get("provider")))
    access_mode = {
        "anonymous_public": "Público anónimo" if spanish else "Anonymous public",
        "authenticated_read_only": "Autenticado de solo lectura" if spanish else "Authenticated read-only",
    }.get(_text(snapshot.get("access_mode")), "No determinado" if spanish else "Undetermined")
    yes = "Sí" if spanish else "Yes"
    no = "No"
    bool_text = lambda value: yes if value is True else no
    capability_states = list(snapshot.get("provider_capability_states") or [])
    rate_limited = any(
        isinstance(item, Mapping) and _text(item.get("state")) == "rate_limited"
        for item in capability_states
    )
    limitation_count = len(list(snapshot.get("provider_collection_limitations") or []))
    exact_locator_count = int(repository_evidence.get("exact_source_locator_count") or 0)

    if spanish:
        lines = [
            f"Proveedor: {provider}.",
            f"Identidad del repositorio: {_text(snapshot.get('repository'))}.",
            f"Revisión inmutable: {_text(snapshot.get('commit_sha'))}.",
            f"Modo de acceso: {access_mode}.",
            f"Credencial del proveedor utilizada: {bool_text(snapshot.get('credential_used'))}.",
            f"Evidencia fuente requerida completa: {bool_text(snapshot.get('required_source_evidence_complete'))}.",
            f"Paginación completa: {bool_text(snapshot.get('pagination_complete'))}.",
            "Estado de límite de solicitudes: Se registró una limitación del proveedor."
            if rate_limited
            else "Estado de límite de solicitudes: Sin limitación activa registrada.",
            f"Huella digital de la fuente: {_text(snapshot.get('provider_source_fingerprint'))}.",
            f"Localizadores de fuente exacta: {exact_locator_count} presentes.",
            f"Identidad de la instantánea de evaluación: {_text(snapshot.get('snapshot_id'))}.",
            f"Limitaciones de recopilación registradas: {limitation_count}.",
            "Revisión humana: Obligatoria.",
            "Aprobación humana: Pendiente de una acción explícita del revisor.",
            "Entrega al cliente: No autorizada.",
        ]
    else:
        lines = [
            f"Provider: {provider}.",
            f"Repository identity: {_text(snapshot.get('repository'))}.",
            f"Immutable revision: {_text(snapshot.get('commit_sha'))}.",
            f"Access mode: {access_mode}.",
            f"Provider credential used: {bool_text(snapshot.get('credential_used'))}.",
            f"Required source evidence complete: {bool_text(snapshot.get('required_source_evidence_complete'))}.",
            f"Pagination complete: {bool_text(snapshot.get('pagination_complete'))}.",
            "Rate-limit status: A provider limitation was recorded."
            if rate_limited
            else "Rate-limit status: No active provider limit was recorded.",
            f"Source fingerprint: {_text(snapshot.get('provider_source_fingerprint'))}.",
            f"Exact-source locators: {exact_locator_count} present.",
            f"Assessment snapshot identity: {_text(snapshot.get('snapshot_id'))}.",
            f"Collection limitations recorded: {limitation_count}.",
            "Human review: Required.",
            "Human approval: Pending explicit reviewer action.",
            "Client delivery: Not authorized.",
        ]

    capability_labels = {
        "repository": ("Repository", "Repositorio"),
        "commits": ("Commits", "Commits"),
        "branches": ("Branches", "Ramas"),
        "tree": ("Source tree", "Árbol de fuentes"),
        "blobs": ("Source objects", "Objetos fuente"),
        "tags": ("Tags", "Etiquetas"),
        "change_requests": ("Change requests", "Solicitudes de cambio"),
        "ci_runs": ("Pipeline runs", "Ejecuciones de canalización"),
        "ci_jobs": ("Pipeline jobs", "Trabajos de canalización"),
        "environments": ("Environments", "Entornos"),
        "deployments": ("Deployments", "Despliegues"),
        "work_items": ("Issues or work items", "Incidencias o elementos de trabajo"),
        "releases": ("Releases", "Versiones"),
        "source_links": ("Exact-source links", "Enlaces de fuente exacta"),
    }
    state_labels = {
        "supported": ("Collected", "Recopilado"),
        "supported_empty": ("Supported but empty", "Compatible, pero vacío"),
        "supported_limited": ("Collected with explicit limits", "Recopilado con límites explícitos"),
        "unavailable_authentication": ("Unavailable without read-only authentication", "No disponible sin autenticación de solo lectura"),
        "unavailable_permission": ("Unavailable with the current permission", "No disponible con el permiso actual"),
        "unavailable_provider": ("Unavailable due to provider limitation", "No disponible por una limitación del proveedor"),
        "unavailable_configuration": ("Unavailable due to repository configuration", "No disponible por la configuración del repositorio"),
        "rate_limited": ("Unavailable because the provider rate limit was reached", "No disponible porque se alcanzó el límite de solicitudes del proveedor"),
        "collection_failed": ("Collection failed and was not treated as complete", "La recopilación falló y no se trató como completa"),
        "not_applicable": ("Not applicable", "No aplicable"),
        "not_assessed": ("Not assessed", "No evaluado"),
        "unsupported": ("Unavailable due to provider limitation", "No disponible por una limitación del proveedor"),
        "not_configured": ("Unavailable due to repository configuration", "No disponible por la configuración del repositorio"),
    }
    for item in capability_states:
        if not isinstance(item, Mapping):
            continue
        capability = _text(item.get("capability"))
        state = _text(item.get("state"))
        label = capability_labels.get(capability, (capability.replace("_", " ").title(), capability.replace("_", " ").title()))[1 if spanish else 0]
        state_label = state_labels.get(state, (state.replace("_", " ").title(), state.replace("_", " ").title()))[1 if spanish else 0]
        lines.append(
            f"Capacidad {label}: {state_label}."
            if spanish
            else f"Capability {label}: {state_label}."
        )
    return lines


def _github_access_diagnostics(
    snapshot: Mapping[str, Any],
    repository_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Expose bounded validation facts, never source bytes or credentials."""
    locators = repository_evidence.get("exact_source_locators")
    fingerprint = _text(repository_evidence.get("provider_source_fingerprint"))
    mode = _text(repository_evidence.get("provider_access_mode"))
    used = repository_evidence.get("provider_credential_used")
    return {
        "github_provider_identity_valid": (
            repository_evidence.get("repository_provider") == "github"
            and repository_evidence.get("repository_provider_instance") == "github.com"
        ),
        "provider_access_observed": repository_evidence.get("provider_access_observed") is True,
        "provider_access_binding_consistent": repository_evidence.get("provider_access_binding_consistent") is True,
        "provider_access_mode_valid": (
            (mode == "anonymous_public" and used is False)
            or (mode == "authenticated_read_only" and used is True)
        ),
        "required_source_evidence_complete": repository_evidence.get("required_source_evidence_complete") is True,
        "repository_identity_matches": _text(repository_evidence.get("repository")) == _text(snapshot.get("repository")),
        "commit_identity_matches": _text(repository_evidence.get("snapshot_commit_sha")) == _text(snapshot.get("commit_sha")),
        "snapshot_identity_matches": _text(repository_evidence.get("assessment_snapshot_id")) == _text(snapshot.get("snapshot_id")),
        "source_fingerprint_present": fingerprint.startswith("sha256:") and len(fingerprint) == 71,
        "retained_source_locator_count": len(locators) if isinstance(locators, list) else 0,
    }


def _github_access_report_snapshot(
    snapshot: Mapping[str, Any],
    repository_evidence: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Validate and project only frozen, observed GitHub access truth."""

    if repository_evidence.get("repository_provider") != "github":
        return None
    if repository_evidence.get("repository_provider_instance") != "github.com":
        return None
    if repository_evidence.get("provider_access_observed") is not True:
        return None
    if repository_evidence.get("provider_access_binding_consistent") is not True:
        return None

    access_mode = _text(repository_evidence.get("provider_access_mode"))
    credential_used = repository_evidence.get("provider_credential_used")
    if not (
        (access_mode == "anonymous_public" and credential_used is False)
        or (
            access_mode == "authenticated_read_only"
            and credential_used is True
        )
    ):
        return None

    required_complete = repository_evidence.get(
        "required_source_evidence_complete"
    )
    pagination_complete = repository_evidence.get(
        "provider_pagination_complete"
    )
    if required_complete is not True:
        return None
    if not isinstance(pagination_complete, bool):
        return None

    repository = _text(repository_evidence.get("repository"))
    commit_sha = _text(repository_evidence.get("snapshot_commit_sha"))
    snapshot_id = _text(repository_evidence.get("assessment_snapshot_id"))
    if not repository or repository != _text(snapshot.get("repository")):
        return None
    if not commit_sha or commit_sha != _text(snapshot.get("commit_sha")):
        return None
    if not snapshot_id or snapshot_id != _text(snapshot.get("snapshot_id")):
        return None

    fingerprint = _text(
        repository_evidence.get("provider_source_fingerprint")
    )
    locators = list(repository_evidence.get("exact_source_locators") or [])
    locator_count = repository_evidence.get("exact_source_locator_count")
    expected_prefix = f"https://github.com/{repository}/blob/{commit_sha}/"
    if not fingerprint.startswith("sha256:") or len(fingerprint) != 71:
        return None
    if (
        not isinstance(locator_count, int)
        or locator_count <= 0
        or locator_count != len(locators)
        or any(
            not isinstance(locator, str)
            or not locator.startswith(expected_prefix)
            or "?" in locator
            or "#" in locator
            for locator in locators
        )
    ):
        return None

    capabilities = list(
        repository_evidence.get("provider_capability_states") or []
    )
    if not capabilities or any(
        not isinstance(item, Mapping)
        or not _text(item.get("capability"))
        or not _text(item.get("state"))
        for item in capabilities
    ):
        return None

    rate_limit_state = repository_evidence.get("provider_rate_limit_state")
    limitations = repository_evidence.get("provider_collection_limitations")
    if not isinstance(rate_limit_state, Mapping):
        return None
    if not isinstance(limitations, list):
        return None

    return {
        "provider": "github",
        "repository": repository,
        "commit_sha": commit_sha,
        "access_mode": access_mode,
        "credential_used": credential_used,
        "required_source_evidence_complete": required_complete,
        "pagination_complete": pagination_complete,
        "provider_rate_limit_state": dict(rate_limit_state),
        "provider_collection_limitations": list(limitations),
        "provider_source_fingerprint": fingerprint,
        "snapshot_id": snapshot_id,
        "provider_capability_states": capabilities,
    }


def collect_hosted_provider_repository_evidence(
    context: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    *,
    store: StorageAdapter | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    active_store = store or STORE
    run_id = _required(context.get("run_id"), "run_id")
    repository = _required(context.get("repository"), "repository")
    snapshot_id = _required(snapshot.get("snapshot_id"), "snapshot_id")
    evidence_id = _evidence_id("snapshot_repo", run_id, repository, snapshot_id)
    complexity_id = _evidence_id("snapshot_complexity", run_id, repository, snapshot_id)
    if snapshot.get("status") != "attached" or _text(snapshot.get("repository")) != repository or _text(snapshot.get("run_id")) != run_id:
        unavailable = {
            "status": "unavailable",
            "evidence_id": evidence_id,
            "run_id": run_id,
            "repository": repository,
            "snapshot_id": snapshot_id,
            "source": "provider_snapshot_bound_read_only",
            "unavailable_data_notes": ["Provider repository evidence requires the exact attached provider snapshot for this run."],
            "human_review_required": True,
            "client_delivery_allowed": False,
        }
        return unavailable, {**unavailable, "evidence_id": complexity_id}

    provider = _required(snapshot.get("provider"), "provider")
    if snapshot_id != repository_snapshot_id(run_id, repository):
        raise ValueError("provider_collection_snapshot_mismatch")
    for key in ("customer_id", "project_id", "commit_sha"):
        if context.get(key) != snapshot.get(key) or not context.get(key):
            raise ValueError("provider_collection_snapshot_mismatch")
    if context.get("repository_provider") and context["repository_provider"] != provider:
        raise ValueError("provider_collection_snapshot_mismatch")
    _require_snapshot_access(context, snapshot.get("access_mode"), snapshot.get("credential_used"))
    collection_payload = _load_collection(snapshot, active_store)
    existing = active_store.get("evidence_items", evidence_id)
    prior_complexity = active_store.get("evidence_items", complexity_id)
    if isinstance(existing, Mapping) and isinstance(existing.get("evidence"), Mapping) and isinstance(prior_complexity, Mapping) and isinstance(prior_complexity.get("evidence"), Mapping):
        bundle = dict(existing["evidence"])
        complexity = dict(prior_complexity["evidence"])
        binding = {
            "run_id": run_id, "repository": repository, "snapshot_id": snapshot_id,
            "snapshot_commit_sha": snapshot.get("commit_sha"), "snapshot_tree_sha": snapshot.get("tree_sha"),
            "customer_id": _text(context.get("customer_id")) or "default_customer",
            "project_id": _text(context.get("project_id")) or "default_project",
        }
        if (any(record.get(key) != value for record in (bundle, complexity) for key, value in binding.items())
                or bundle.get("repository_provider") != provider
                or bundle.get("repository_provider_instance") != snapshot.get("provider_instance")
                or bundle.get("provider_pagination_complete") is not snapshot.get("pagination_complete")
                or bundle.get("provider_source_fingerprint") != snapshot.get("provider_source_fingerprint")
                or bundle.get("provider_repository_id") != snapshot.get("provider_repository_id")
                or bundle.get("provider_access_mode") != snapshot.get("access_mode")
                or bundle.get("provider_credential_used") is not snapshot.get("credential_used")):
            raise ValueError("provider_collection_snapshot_mismatch")
        bundle["idempotent_reuse"] = complexity["idempotent_reuse"] = True
        return bundle, complexity
    adapted = _adapt_payload(provider, collection_payload)
    if adapted.warnings:
        raise ValueError("provider_collection_canonical_warnings:" + ",".join(adapted.warnings))
    envelope = adapted.envelope
    notes = list(getattr(envelope, "collection_limitations", ()) or ())

    with tempfile.TemporaryDirectory(prefix="nico-provider-evidence-") as temporary:
        root = Path(temporary)
        from nico import scanner_worker as scanner_base

        repo_path, actual_sha, checkout_notes = checkout_hosted_provider_snapshot(
            repository,
            _text(snapshot.get("commit_sha")),
            root,
            scanner_base.clean_env(root),
            access_mode=_text(snapshot.get("access_mode")),
            credential_used=snapshot.get("credential_used"),
        )
        notes.extend(checkout_notes)
        if repo_path is None or actual_sha != _text(snapshot.get("commit_sha")).casefold():
            unavailable = {
                "status": "unavailable",
                "evidence_id": evidence_id,
                "run_id": run_id,
                "repository": repository,
                "snapshot_id": snapshot_id,
                "source": f"{provider}_snapshot_bound_read_only",
                "unavailable_data_notes": sorted({_text(item) for item in notes if _text(item)}),
                "human_review_required": True,
                "client_delivery_allowed": False,
            }
            return unavailable, {**unavailable, "evidence_id": complexity_id}
        profile = _profile_checkout(repo_path)

    files = profile["files"]
    paths = profile["tree_paths"]
    notes.extend(profile["unavailable"])
    workflows: dict[str, str] = {path: files[path] for path in _workflow_paths(provider, paths) if path in files}
    dependencies = collect_dependencies(files)
    source_scan = analyze_source_signals(files)
    source_paths = [path for path in paths if path.lower().endswith((*SOURCE_SUFFIXES, ".cs", ".java", ".go", ".rs")) and "/test" not in path.casefold() and not path.casefold().startswith("test")]

    ci_runs = [asdict(item) for item in envelope.ci_runs]
    ci_jobs = [asdict(item) for item in getattr(envelope, "ci_jobs", ())]
    deployments = [asdict(item) for item in getattr(envelope, "deployments", ())]
    changes = [asdict(item) for item in envelope.change_requests]
    success_runs = sum(_state_success(item.get("conclusion") or item.get("status")) for item in ci_runs)
    failed_runs = sum(_state_failure(item.get("conclusion") or item.get("status")) for item in ci_runs)
    success_jobs = sum(_state_success(item.get("conclusion") or item.get("status")) for item in ci_jobs)
    failed_jobs = sum(_state_failure(item.get("conclusion") or item.get("status")) for item in ci_jobs)
    success_deployments = sum(_state_success(item.get("status")) for item in deployments)
    failed_deployments = sum(_state_failure(item.get("status")) for item in deployments)
    snapshot_sha = _text(snapshot.get("commit_sha"))
    capability_states = [asdict(item) for item in getattr(envelope, "capability_status", ())]

    bundle = {
        "status": "attached",
        "evidence_id": evidence_id,
        "run_id": run_id,
        "repository": repository,
        "customer_id": context.get("customer_id") or "default_customer",
        "project_id": context.get("project_id") or "default_project",
        "source": f"{provider}_snapshot_bound_read_only",
        "authorization_scope": "authorized defensive repository assessment",
        "snapshot_id": snapshot_id,
        "snapshot_commit_sha": snapshot_sha,
        "snapshot_tree_sha": snapshot.get("tree_sha") or "",
        "snapshot_captured_at": snapshot.get("captured_at") or "",
        "repository_provider": provider,
        "repository_provider_instance": snapshot.get("provider_instance") or "",
        "provider_repository_id": snapshot.get("provider_repository_id") or "",
        "provider_access_mode": snapshot.get("access_mode") or "",
        "provider_credential_used": snapshot.get("credential_used") is True,
        "required_source_evidence_complete": snapshot.get("required_source_evidence_complete") is True,
        "provider_pagination_complete": snapshot.get("pagination_complete") is True,
        "provider_rate_limit_state": dict(snapshot.get("provider_rate_limit_state") or {}),
        "provider_collection_limitations": list(snapshot.get("provider_collection_limitations") or []),
        "provider_source_fingerprint": snapshot.get("provider_source_fingerprint") or "",
        "exact_source_locator_count": len(envelope.exact_source_locators),
        "assessment_snapshot_id": snapshot_id,
        "provider_capability_states": capability_states,
        "code_evidence_scope": "Repository files, manifests, CI configuration, source signals, and complexity are read from the exact immutable provider revision.",
        "operational_evidence_scope": "Change requests and provider-native CI/job/deployment records are separately retained provider evidence and do not mutate exact-revision code truth.",
        "repository_metadata": {
            "full_name": repository,
            "provider": provider,
            "repository_id": snapshot.get("provider_repository_id") or "",
            "default_branch": snapshot.get("default_branch") or "",
            "visibility": snapshot.get("repository_visibility") or "authorized_provider_scope",
            "commit_sha": snapshot_sha,
            "tree_sha": snapshot.get("tree_sha") or "",
        },
        "file_evidence": {
            "files_profiled": len(files),
            "tree_paths_seen": len(paths),
            "sampled_paths": sorted(files)[:40],
            "top_level_items": profile["root_items"][:40],
            "snapshot_commit_sha": snapshot_sha,
        },
        "architecture_evidence": {
            "source_file_count": len(source_paths),
            "test_path_count": sum("test" in path.casefold() for path in paths),
            "documentation_path_count": sum(path.casefold().endswith(".md") or path.startswith("docs/") for path in paths),
            "deployment_manifests": sorted(path for path in paths if path.rsplit("/", 1)[-1] in {"Dockerfile", "Procfile", "render.yaml", "railway.json", "railway.toml", "fly.toml", "vercel.json"})[:20],
            "top_level_directories": [item for item in profile["root_items"] if "." not in item][:30],
            "snapshot_commit_sha": snapshot_sha,
        },
        "dependency_evidence": {
            "manifest_paths": sorted(path for path in files if path.rsplit("/", 1)[-1] in {"requirements.txt", "pyproject.toml", "Pipfile", "Pipfile.lock", "poetry.lock", "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}),
            "lockfile_paths": sorted(path for path in files if path.rsplit("/", 1)[-1] in {"Pipfile.lock", "poetry.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}),
            "dependency_entries": len(dependencies),
            "ecosystems": sorted({_text(item.get("ecosystem")) or "unknown" for item in dependencies}),
            "snapshot_commit_sha": snapshot_sha,
        },
        "activity_evidence": {
            "status": "provider_operational_evidence",
            "change_requests_returned": len(changes),
            "merged_pull_requests": sum(_text(item.get("state")).casefold() in {"merged", "completed"} for item in changes),
            "open_pull_requests": sum(_text(item.get("state")).casefold() in {"open", "opened", "active"} for item in changes),
            "sample_pull_requests": changes[:10],
        },
        "workflow_evidence": {
            "workflow_files": sorted(workflows),
            "workflow_file_count": len(workflows),
            "workflow_configuration_snapshot_sha": snapshot_sha,
            "workflow_run_count": len(ci_runs),
            "successful_runs": success_runs,
            "non_success_runs": failed_runs,
            "runs_matching_snapshot_sha": sum(_text(item.get("revision")).casefold() == snapshot_sha.casefold() for item in ci_runs),
            "explicit_permissions_present": None,
            "permission_control_assessed": False,
            "permission_control_state": "not_assessed",
            "provider_native_ci_evidence": True,
            "repository_provider": provider,
            "ci_provider": provider,
            "external_ci_is_separate": True,
            "job_evidence": {
                "jobs_observed": len(ci_jobs),
                "successful_jobs": success_jobs,
                "non_success_jobs": failed_jobs,
                "job_success_rate": round(success_jobs / len(ci_jobs), 4) if ci_jobs else None,
            },
            "deployment_evidence": {
                "deployments_observed": len(deployments),
                "successful_deployments": success_deployments,
                "non_success_deployments": failed_deployments,
            },
            "jobs_observed": len(ci_jobs),
            "successful_jobs": success_jobs,
            "non_success_jobs": failed_jobs,
            "job_success_rate": round(success_jobs / len(ci_jobs), 4) if ci_jobs else None,
            "deployments_observed": len(deployments),
            "successful_deployments": success_deployments,
            "non_success_deployments": failed_deployments,
            "ci_runtime_guardrail": "Provider-native CI evidence is operational evidence. CI configuration is evaluated from the exact immutable repository revision.",
        },
        "code_signal_evidence": {
            "todo_fixme_security_notes": len(source_scan.get("todos") or []),
            "risk_pattern_hits": len(source_scan.get("risks") or []),
            "risk_records": list(source_scan.get("risk_records") or [])[:50],
            "excluded_non_production_risk_count": len(source_scan.get("excluded_non_production_risks") or []),
            "potential_secret_pattern_hits": len(source_scan.get("secrets") or []),
            "verified_example_placeholder_secret_count": len(source_scan.get("verified_example_placeholder_secrets") or []),
            "test_files_profiled": len(source_scan.get("test_paths") or []),
            "documentation_files_profiled": len(source_scan.get("docs") or []),
            "analysis_version": source_scan.get("analysis_version"),
            "executable_source_only": source_scan.get("executable_source_only") is True,
            "comments_and_strings_excluded": source_scan.get("comments_and_strings_excluded") is True,
            "snapshot_commit_sha": snapshot_sha,
        },
        "unavailable_data_notes": sorted({_text(item) for item in notes if _text(item)}),
        "retention_note": "Only summarized evidence and bounded sampled-file analysis are retained; provider credentials and raw CI logs are not retained.",
        "idempotent_reuse": False,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }
    bundle["architecture_evidence"]["source_observation"] = analyze_source_architecture(
        files, run_id=run_id, repository=repository, commit_sha=snapshot_sha, snapshot_id=snapshot_id,
    )
    measured = collect_complexity_evidence(files)
    coverage = profile_coverage(profile, measured)
    bundle["file_evidence"]["profile_coverage"] = coverage
    complexity = {
        **measured,
        "profile_coverage": coverage,
        "evidence_id": complexity_id,
        "run_id": run_id,
        "repository": repository,
        "customer_id": bundle["customer_id"],
        "project_id": bundle["project_id"],
        "source": f"{provider}_snapshot_bound_complexity",
        "snapshot_id": snapshot_id,
        "snapshot_commit_sha": snapshot_sha,
        "snapshot_tree_sha": snapshot.get("tree_sha") or "",
        "profiled_file_count": len(files),
        "idempotent_reuse": False,
        "human_review_required": True,
        "client_delivery_allowed": False,
        "guardrail": "Complexity measurements cover only readable sampled source files from the exact provider revision.",
    }
    _persist_evidence(bundle, active_store, "provider-snapshot-repository-evidence.json")
    _persist_evidence(complexity, active_store, "provider-snapshot-complexity-evidence.json")
    return bundle, complexity


def _operator_required(token: str) -> None:
    allowed, status = require_admin_write(token)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "authorized_nico_operator_required",
                "admin_write": status,
                "human_review_required": True,
                "client_delivery_allowed": False,
            },
        )


def _operator_intake(request: Request, payload: Mapping[str, Any], token: str) -> dict[str, Any]:
    _operator_required(token)
    if not isinstance(payload, Mapping):
        raise TypeError("request_body_must_be_object")
    if payload.get("authorized") is not True or payload.get("authorization_confirmed") is not True:
        raise ValueError("explicit_authorization_required")
    assert_no_raw_provider_credentials(payload)

    # Final-report engagement identity belongs to authoritative intake, not a
    # later review note. Validate before rollout, acquisition, or run creation.
    # Legacy identity-free internal diagnostic runs retain their existing scope.
    if "client_name" in payload or "project_name" in payload or _text(payload.get("execution_mode")).casefold() == "production_engagement":
        from nico.phase3_engagement_intake_v1 import validate_and_enrich_intake, client_delivery_identity_valid

        payload = validate_and_enrich_intake(payload)
        if not client_delivery_identity_valid({
            "identity": {"customer_id": payload.get("customer_id"), "project_id": payload.get("project_id")},
            "human_evidence": {"modules": payload.get("human_evidence") or {}},
        }):
            raise ValueError("client_delivery_identity_required_for_final_approval")

    provider = _provider(payload.get("provider") or "github")
    provider_repository = _required(payload.get("repository"), "repository")
    customer_id = _required(payload.get("customer_id") or "default_customer", "customer_id")
    project_id = _required(payload.get("project_id") or "default_project", "project_id")
    assessment_depth = _required(payload.get("assessment_depth") or "strategic", "assessment_depth")
    from nico.ordinary_report_language_release_v1 import normalize_new_report_language
    report_language = normalize_new_report_language(payload.get("report_language"))
    organization = _text(payload.get("provider_organization"))
    provider_project = _text(payload.get("provider_project"))
    repository = canonical_repository_label(provider, provider_repository, organization=organization, project=provider_project)
    requested_sha = requested_provider_revision(payload, provider)
    from nico.ordinary_report_language_release_v1 import require_new_report_language
    require_new_report_language(report_language)
    run_id = f"comprun_{uuid4().hex}"
    ledger_id = f"ledger_comprehensive_{uuid4().hex}"

    registry = getattr(request.app.state, ROLLOUT_STATE_KEY, None)
    if not isinstance(registry, ProviderRolloutRegistry):
        raise ValueError("provider_rollout_control_unavailable")
    try:
        registry.preflight(
            {
                "provider": provider.value,
                "client_id": customer_id,
                "project_id": project_id,
                "session_id": _required(payload.get("session_id") or f"operator:{customer_id}:{project_id}", "session_id"),
                "run_id": run_id,
                "locale": report_language,
                "execution_mode": _text(payload.get("execution_mode") or "internal_test"),
                "expected_capability_revision": payload.get("expected_capability_revision"),
                "ci_provider": payload.get("ci_provider") or provider.value,
            },
            operator_authorized=True,
        )
    except ProviderRolloutError as exc:
        # This catch is deliberately before acquisition and controller.start.
        # Do not classify later provider/controller errors as a no-run receipt.
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "phase": "provider_preflight",
            "assessment_started": False, "retryable": False,
            "human_review_required": True, "client_delivery_allowed": False,
        }) from exc

    if provider is ProviderKind.GITHUB:
        snapshot = capture_repository_snapshot(
            {
                "run_id": run_id,
                "repository": normalize_repository(provider_repository),
                "customer_id": customer_id,
                "project_id": project_id,
                "authorized": True,
                "authorized_by": _required(payload.get("authorized_by") or "nico_operator", "authorized_by"),
                "authorization_scope": _required(payload.get("authorization_scope") or "authorized defensive repository assessment", "authorization_scope"),
                "expected_commit_sha": requested_sha,
            }
        )
    else:
        snapshot = capture_hosted_provider_snapshot(
            {
                "run_id": run_id,
                "repository": repository,
                "provider_repository": provider_repository,
                "provider_organization": organization,
                "provider_project": provider_project,
                "customer_id": customer_id,
                "project_id": project_id,
                "expected_commit_sha": requested_sha,
                "provider_access_mode": ProviderAccessMode.AUTHENTICATED_READ_ONLY.value,
                "provider_credential_fallback_authorized": True,
            },
            provider,
        )
    if snapshot.get("status") != "attached" or not _text(snapshot.get("commit_sha")):
        raise ValueError("repository_snapshot_unavailable")

    response = api_routes._controller(request).start(
        {
            "repository": repository,
            "commit_sha": snapshot["commit_sha"],
            **({
                "repository_provider": provider.value,
                "provider_access_mode": snapshot["access_mode"],
                "provider_credential_used": snapshot["credential_used"],
            } if provider is not ProviderKind.GITHUB else {}),
            "run_id": run_id,
            "evidence_ledger_id": ledger_id,
            "customer_id": customer_id,
            "project_id": project_id,
            "assessment_depth": assessment_depth,
            "report_language": report_language,
            "human_evidence": payload.get("human_evidence"),
            "client_name": payload.get("client_name"),
            "project_name": payload.get("project_name"),
            "authorized": True,
            "authorization_confirmed": True,
        }
    )
    return api_routes._with_runtime_truth(
        request,
        {
            **response,
            "operation": "operator_provider_intake_started",
            "repository_provider": provider.value,
            "provider_repository": provider_repository,
            "repository_snapshot": snapshot,
            "operator_run_only": True,
            "customer_self_service": False,
        },
    )


def install_hosted_provider_comprehensive_runtime(app: FastAPI) -> dict[str, Any]:
    providers = getattr(app.state, PROVIDER_STATE_KEY, None)
    if not isinstance(providers, dict):
        raise RuntimeError("comprehensive_capability_provider_registry_unavailable")

    current_repository_provider = providers.get("repository_evidence")
    if not callable(current_repository_provider):
        raise RuntimeError("comprehensive_repository_evidence_provider_unavailable")
    if not getattr(current_repository_provider, "_nico_hosted_provider_parity_v1", False):
        original_repository_provider = current_repository_provider

        def repository_evidence_provider(context: dict[str, Any]) -> dict[str, Any]:
            snapshot = native._snapshot(context)
            if _text(snapshot.get("provider")) in {
                ProviderKind.GITLAB.value,
                ProviderKind.BITBUCKET_CLOUD.value,
                ProviderKind.AZURE_DEVOPS.value,
            }:
                repository_evidence, complexity_evidence = collect_hosted_provider_repository_evidence(context, snapshot)
                if repository_evidence.get("status") != "attached":
                    return native._result(
                        context,
                        "blocked",
                        reason="snapshot_repository_evidence_unavailable",
                        repository_evidence=repository_evidence,
                        complexity_evidence=complexity_evidence,
                        unavailable_data_notes=repository_evidence.get("unavailable_data_notes") or [],
                    )
                files = repository_evidence.get("file_evidence") if isinstance(repository_evidence.get("file_evidence"), Mapping) else {}
                architecture = repository_evidence.get("architecture_evidence") if isinstance(repository_evidence.get("architecture_evidence"), Mapping) else {}
                workflows = repository_evidence.get("workflow_evidence") if isinstance(repository_evidence.get("workflow_evidence"), Mapping) else {}
                return native._result(
                    context,
                    summary="Exact-revision provider repository, dependency, architecture, workflow, activity, and complexity evidence were attached through the canonical provider-neutral path.",
                    repository_evidence=repository_evidence,
                    complexity_evidence=complexity_evidence,
                    provider_access_evidence=_provider_access_report_evidence(
                        context,
                        snapshot,
                        repository_evidence,
                    ),
                    evidence={
                        "repository_provider": snapshot.get("provider"),
                        "repository_evidence_id": repository_evidence.get("evidence_id"),
                        "complexity_evidence_id": complexity_evidence.get("evidence_id"),
                        "snapshot_commit_sha": repository_evidence.get("snapshot_commit_sha"),
                        "files_profiled": files.get("files_profiled", 0),
                        "tree_paths_seen": files.get("tree_paths_seen", 0),
                        "source_file_count": architecture.get("source_file_count", 0),
                        "workflow_file_count": workflows.get("workflow_file_count", 0),
                    },
                    unavailable_data_notes=repository_evidence.get("unavailable_data_notes") or [],
                )

            original = original_repository_provider(context)
            if _text(snapshot.get("provider")) not in {"", ProviderKind.GITHUB.value}:
                return original
            if original.get("status") != "complete":
                return original
            repository_evidence = (
                original.get("repository_evidence")
                if isinstance(original.get("repository_evidence"), Mapping)
                else {}
            )
            access_snapshot = _github_access_report_snapshot(
                snapshot,
                repository_evidence,
            )
            if access_snapshot is None:
                return native._result(
                    context,
                    "blocked",
                    reason="github_provider_access_evidence_unavailable",
                    evidence=_github_access_diagnostics(snapshot, repository_evidence),
                    repository_evidence=repository_evidence,
                    complexity_evidence=original.get("complexity_evidence") or {},
                    unavailable_data_notes=sorted(
                        {
                            *(
                                repository_evidence.get(
                                    "unavailable_data_notes"
                                )
                                or []
                            ),
                            (
                                "Frozen GitHub provider-access truth was missing, "
                                "incomplete, or inconsistent."
                            ),
                        }
                    ),
                )
            enriched = dict(original)
            enriched["provider_access_evidence"] = (
                _provider_access_report_evidence(
                    context,
                    access_snapshot,
                    repository_evidence,
                )
            )
            return enriched

        setattr(repository_evidence_provider, "_nico_hosted_provider_parity_v1", True)
        providers["repository_evidence"] = repository_evidence_provider
        setattr(app.state, PROVIDER_STATE_KEY, providers)

    current_clone = snapshot_worker.clone_repository_at_snapshot
    if not getattr(current_clone, _PATCH_MARKER, False):
        original_clone = current_clone

        def clone_repository_at_snapshot(repository: str, commit_sha: str, workspace: Path, env: dict[str, str]):
            if _clone_spec(repository) is None:
                return original_clone(repository, commit_sha, workspace, env)
            credential_used = {
                "true": True,
                "false": False,
            }.get(_text(env.get("NICO_PROVIDER_CREDENTIAL_USED")).casefold())
            return checkout_hosted_provider_snapshot(
                repository,
                commit_sha,
                workspace,
                env,
                access_mode=env.get("NICO_PROVIDER_ACCESS_MODE"),
                credential_used=credential_used,
            )

        setattr(clone_repository_at_snapshot, _PATCH_MARKER, True)
        setattr(clone_repository_at_snapshot, "_nico_previous", original_clone)
        snapshot_worker.clone_repository_at_snapshot = clone_repository_at_snapshot

    route_count = sum(
        1
        for route in app.routes
        if str(getattr(route, "path", "")) == OPERATOR_INTAKE_ROUTE
        and "POST" in {str(method).upper() for method in (getattr(route, "methods", set()) or set())}
    )
    if route_count == 0:
        @app.post(OPERATOR_INTAKE_ROUTE)
        async def operator_comprehensive_intake(
            request: Request,
            x_nico_admin_token: str = Header(default=""),
        ) -> dict[str, Any]:
            try:
                payload = await request.json()
                return await run_in_threadpool(_operator_intake, request, payload, x_nico_admin_token)
            except HTTPException:
                raise
            except Exception as exc:
                raise api_routes._translate_error(exc) from exc

        app.openapi_schema = None
        route_count = 1
    if route_count != 1:
        raise RuntimeError("provider_operator_comprehensive_intake_route_missing_or_duplicated")

    status = {
        "artifact_schema": VERSION,
        "status": "installed",
        "major_hosted_provider_count": 4,
        "github_regression_path_preserved": True,
        "gitlab_comprehensive_runtime_bound": True,
        "bitbucket_cloud_comprehensive_runtime_bound": True,
        "azure_devops_comprehensive_runtime_bound": True,
        "same_scanner_pipeline": True,
        "same_candidate_triage_report_pipeline": True,
        "operator_run_only": True,
        "customer_self_service": False,
        "credentials_server_side_only": True,
        "exact_revision_required": True,
        "human_review_required": True,
        "client_delivery_allowed": False,
        "operator_intake_route_count": route_count,
    }
    app.state.nico_hosted_provider_comprehensive_runtime = status
    return status


__all__ = [
    "OPERATOR_INTAKE_ROUTE",
    "VERSION",
    "_access_mode",
    "assert_no_raw_provider_credentials",
    "build_hosted_provider_client",
    "canonical_repository_label",
    "capture_hosted_provider_snapshot",
    "checkout_hosted_provider_snapshot",
    "collect_hosted_provider_repository_evidence",
    "install_hosted_provider_comprehensive_runtime",
    "normalize_submitted_provider_repository",
]
