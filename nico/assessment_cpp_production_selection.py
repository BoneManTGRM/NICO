"""Release-owned generic selection for the configure-first C/C++ child.

Public assessment payloads cannot choose this profile. Selection requires an
exact attached GitHub snapshot, complete tree inventory, generic C/C++ + root
CMake evidence, anonymous public source access, a release-bound enablement, and
the exact qualified worker image config ID supplied by deployment settings.
"""
from __future__ import annotations
from hashlib import sha256
import json
import os
import re

from nico.assessment_cpp_cmake_policy import MAX_CMAKE_BYTES, POLICY
from nico.assessment_cpp_release_binding import release_binding
from nico.assessment_cpp_configure_first_contract import (
    PROFILE, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, ctest_sanitizer_scope, maximum_wall_seconds,
)

# Mutually exclusive with the existing generic qualification mode.
REQUESTER_CTEST_MODE = "requester-ctest-v1"
_ENABLED_MODES = ("1", REQUESTER_CTEST_MODE)

_SOURCE_SUFFIXES=('.c','.cc','.cpp','.cxx')
_RUNTIME_PATHS=frozenset({
    'test/functional/test_runner.py','test/fuzz/test_runner.py',
    'src/test/fuzz/CMakeLists.txt','src/test/fuzz/connect_block.cpp',
})


def _settings(environ, release_revision):
    enabled=environ.get('NICO_CPP_CONFIGURE_FIRST_ENABLED') in _ENABLED_MODES
    dispatch=environ.get('NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED')=='1'
    image=environ.get('NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID','')
    qualified=environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE','')
    run_id=environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID','')
    artifact=environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256','')
    if (not enabled or not dispatch
            or re.fullmatch(r'sha256:[0-9a-f]{64}',image) is None
            or re.fullmatch(r'[0-9a-f]{40}',qualified) is None
            or qualified != release_revision
            or re.fullmatch(r'[1-9][0-9]{0,19}',run_id) is None
            or re.fullmatch(r'[0-9a-f]{64}',artifact) is None):
        return None
    if environ.get('NICO_CPP_CONFIGURE_FIRST_ENABLED') == REQUESTER_CTEST_MODE:
        return release_binding(environ, release_revision)
    return {'image_config_id':image,'qualification_run_id':int(run_id),
            'qualification_artifact_sha256':artifact}


def configure_first_readiness(*, environ=None, release_revision=None):
    """Expose static selection conditions without credentials or native-run claims."""
    if environ is None:
        environ = os.environ
    if release_revision is None:
        try:
            from nico.github_actions_proof_auth_v1 import expected_release_sha
            release_revision = expected_release_sha()
        except Exception:
            release_revision = ''
    checks = {
        'enabled': environ.get('NICO_CPP_CONFIGURE_FIRST_ENABLED') in _ENABLED_MODES,
        'dispatch_enabled': environ.get('NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED') == '1',
        'image_configured': re.fullmatch(r'sha256:[0-9a-f]{64}', environ.get('NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID', '')) is not None,
        'release_bound': (re.fullmatch(r'[0-9a-f]{40}', str(release_revision or '')) is not None
            and environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE') == release_revision),
        'qualification_receipt_configured': (
            re.fullmatch(r'[1-9][0-9]{0,19}', environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID', '')) is not None
            and re.fullmatch(r'[0-9a-f]{64}', environ.get('NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256', '')) is not None),
    }
    if environ.get('NICO_CPP_CONFIGURE_FIRST_ENABLED') == REQUESTER_CTEST_MODE:
        checks['full_project_retrieval_bound'] = release_binding(environ, release_revision) is not None
    return {'schema': 'nico.cpp-selection-readiness.v1', **checks,
        'selection_settings_valid': all(checks.values()),
        'reason': next((name + '_not_satisfied' for name, passed in checks.items() if not passed), ''),
        'evidence_scope': 'configuration_only', 'native_run_success_inferred': False}


def requester_native_context(context):
    from nico.self_serve_candidate.run_identity import is_requester_run_id

    return (is_requester_run_id(context.get("run_id"))
            and (str(context.get("customer_id", "")).startswith("github-user-")
                 or str(context.get("project_id", "")).startswith("github-repository-")))


def _source_paths(snapshot, evidence):
    if not isinstance(snapshot,dict) or not isinstance(evidence,dict):
        return None
    if (snapshot.get('status')!='attached' or snapshot.get('exact_commit_verified') is not True
            or snapshot.get('provider')!='github'
            or snapshot.get('access_mode')!='anonymous_public'
            or snapshot.get('credential_used') is not False
            or re.fullmatch(r'[0-9a-f]{40}',str(snapshot.get('commit_sha') or '')) is None
            or re.fullmatch(r'[0-9a-f]{40}',str(snapshot.get('tree_sha') or '')) is None):
        return None
    manifest=evidence.get('execution_input_manifest')
    if (not isinstance(manifest,dict) or manifest.get('schema')!='nico.snapshot-execution-inputs.v1'
            or manifest.get('snapshot_identity_verified') is not True
            or manifest.get('inventory_complete') is not True
            or manifest.get('snapshot_commit_sha')!=snapshot['commit_sha']
            or manifest.get('snapshot_tree_sha')!=snapshot['tree_sha']):
        return None
    paths=manifest.get('inventory_paths')
    if not isinstance(paths, list) or not all(isinstance(path, str) and path for path in paths):
        return None
    return paths


def _native_candidate(paths):
    return ("CMakeLists.txt" in paths and any(path.lower().endswith(_SOURCE_SUFFIXES) for path in paths))


def requester_source_supported(snapshot, evidence) -> bool | None:
    """Return None for unverified evidence and False for a known unsupported source.

    True nominates a candidate. Only the worker can establish actual target membership.
    """
    paths = _source_paths(snapshot, evidence)
    if paths is None:
        return None
    manifest = evidence["execution_input_manifest"]
    # The complete execution manifest is authoritative for the inventory.
    # Older snapshots may omit duplicated provider fields, never contradict them.
    if (any(record.get("provider_access_mode", "anonymous_public") != "anonymous_public"
            or record.get("provider_credential_used", False) is not False
            or record.get("provider_access_observed", True) is not True for record in (snapshot, evidence))
            or evidence.get("provider_access_binding_consistent", True) is not True
            or evidence.get("required_source_evidence_complete", True) is not True
            or snapshot.get("provider_instance", "github.com") != "github.com"
            or snapshot.get("repository_visibility") in ("private", "internal")
            or snapshot.get("expected_commit_sha", snapshot["commit_sha"]) != snapshot["commit_sha"]
            or any(snapshot[key] != evidence[key] for key in ("run_id", "repository", "snapshot_id")
                   if key in snapshot and key in evidence)
            or evidence.get("repository_provider", "github") != "github"
            or evidence.get("repository_provider_instance", "github.com") != "github.com"
            or evidence.get("snapshot_commit_sha", snapshot["commit_sha"]) != snapshot["commit_sha"]
            or evidence.get("snapshot_tree_sha", snapshot["tree_sha"]) != snapshot["tree_sha"]):
        return None
    # Excluded symlinks, submodules and LFS pointers cannot nominate either
    # the root build or a translation unit for this snapshot.
    excluded = manifest.get("excluded_paths")
    unverified = manifest.get("unverified_paths", [])
    for items in (paths, excluded, unverified):
        if (not isinstance(items, list) or not all(isinstance(path, str) and path for path in items)
                or items != sorted(set(items))):
            return None
    try:
        body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError, RecursionError):
        return None
    if sha256(encoded).hexdigest() != manifest.get("manifest_sha256"):
        return None
    candidates = set(paths).difference(excluded)
    if len(paths) > 20000 or not _native_candidate(candidates):
        return False
    if not _native_candidate(candidates.difference(unverified)):
        return None
    # The bounded report sample need not contain the root. When it does,
    # reject sizes the worker's CMake policy cannot consume before dispatch.
    members = manifest.get("members", {})
    if not isinstance(members, dict):
        return None
    if "CMakeLists.txt" in members:
        root = members["CMakeLists.txt"]
        if not isinstance(root, dict) or type(root.get("bytes")) is not int:
            return None
        return 0 < root["bytes"] <= MAX_CMAKE_BYTES
    return True


def select_configure_first_contract(repo_step, *, environ=None, release_revision=None,
                                    authorize_requester=None, requester_run=False):
    if not isinstance(repo_step,dict) or repo_step.get('status')!='complete':
        return None
    snapshot=repo_step.get('repository_snapshot')
    evidence=repo_step.get('repository_evidence')
    if environ is None:
        environ = os.environ
    requester_mode = environ.get('NICO_CPP_CONFIGURE_FIRST_ENABLED') == REQUESTER_CTEST_MODE
    if requester_mode:
        if requester_source_supported(snapshot, evidence) is not True:
            return None
    else:
        paths = _source_paths(snapshot, evidence)
        if paths is None or len(paths) > 20000 or not _native_candidate(paths):
            return None
    if release_revision is None:
        try:
            from nico.github_actions_proof_auth_v1 import expected_release_sha
            release_revision=expected_release_sha()
        except Exception:
            return None
    qualification=_settings(environ,release_revision)
    if qualification is None:
        return None
    if requester_mode:
        if ('image_manifest' not in qualification
                or authorize_requester is None or authorize_requester(snapshot) is not True):
            return None
        return configure_first_contract(SCHEMA_V4, snapshot['tree_sha'], qualification['image_config_id'],
                                        worker_release=qualification)
    elif requester_run:
        # Generic qualification never grants a private request native execution.
        return None
    else:
        schema = SCHEMA_V3 if _RUNTIME_PATHS <= set(paths) else SCHEMA_V2
    return configure_first_contract(schema, snapshot['tree_sha'], qualification['image_config_id'])


def configure_first_contract(schema, tree_sha, image_config_id, *, worker_release=None):
    """Build the same fixed worker input for the installed product and its owned control."""
    if schema not in (SCHEMA_V2, SCHEMA_V3, SCHEMA_V4):
        raise ValueError("unsupported_configure_first_schema")
    configuration = {
        "schema": schema, "platform": "linux/amd64", "expected_tree_sha": tree_sha,
        "project_option_policy": POLICY, "source_byte_limit": 64 * 1024 * 1024,
        "baseline_execution": {
            "schema": "nico.cpp-baseline-execution.v2", "profile": "cpp-baseline-qualification-v1",
            "freeze_compilation_database": "after_configuration_before_build",
            "build_seconds": 1200, "test_seconds": 720, "test_case_seconds": 180, "parallel": 4,
        },
        "capabilities": {
            "capture_generated_context": True, "project_compiler_evidence": True,
            "project_static_analysis": True, "extended_compiler_budget": True, "compiler_environment": True,
        },
    }
    if worker_release is not None:
        configuration["worker_release"] = dict(worker_release)
    if schema == SCHEMA_V4:
        configuration["runtime_scope"] = ctest_sanitizer_scope()
    elif schema == SCHEMA_V3:
        configuration["runtime_scope"] = {
            "schema": "nico.cpp-runtime-scope.v1", "total_seconds": 6000,
            "functional_policy": "source-declared-functional-v1", "functional_seconds": 900,
            "sanitizers": ["address", "undefined"], "sanitizer_build_seconds": 1200,
            "sanitizer_test_seconds": 900, "sanitizer_test_case_seconds": 300,
            "fuzz_policy": "source-declared-libfuzzer-v1", "fuzz_replay_runs": 1,
            "fuzz_campaign_runs": 256, "fuzz_campaign_seconds": 300, "parallel": 4,
        }
    return {
        "profile": PROFILE, "tool_version": "2.17.1", "image_digest": image_config_id,
        "configuration": configuration, "targets": {},
        "limits": {"max_attempts": 1, "wall_seconds": maximum_wall_seconds(schema), "lease_seconds": 300},
        "max_receipt_bytes": 8 * 1024 * 1024,
    }
