"""Materialize the one pinned NICO-owned CMake control through the ordinary source adapter."""
from hashlib import sha256
from pathlib import Path
import subprocess
from time import monotonic
from urllib.parse import quote

from nico.assessment_cpp_cmake_policy import POLICY
from nico.assessment_cpp_configure_first_contract import (
    PROFILE, SCHEMA_V4, ctest_sanitizer_scope, maximum_wall_seconds,
)
from nico.assessment_worker_receipts import canonical_bytes, validate_contract
from nico.assessment_worker_launch import provision_image
from nico.assessment_worker_source import acquire_public_github_inputs
from nico.repository_snapshot import _git_environment
from scripts.qualify_cpp_full_project_integration import write_fixture_tree
from scripts.qualify_cpp_project_generated_context import fixture
from tests.test_self_serve_requester_handoff import FORM

FIXTURE_COMMIT = "536e3322e214a1e832c4a18477a9d68ea752e0d9"
FIXTURE_TREE = "1991822f35d07ccea6beb3880c10aa0a0aff8830"
FIXTURE_POPULATION = "68602bda23ca20a29259b9056772dd6b841eb2417ecf55fa072918c9a7edc6e6"
# Published and independently pulled by full-project image release 37191646341, attempt 1.
IMAGE_MANIFEST = "ghcr.io/bonemantgrm/nico/assessment-cppcheck@sha256:9cbc66936c3a91dc6f3ba5dec78c5cead180bd1958e1c6a9144ab42e47028e48"
IMAGE_CONFIG = "sha256:4212f9c4abdea7c293cc3305e0c8fa5cc6106e501621cf8e086742ccb6169233"


def _contract(image):
    configuration = {
        "schema": SCHEMA_V4, "platform": "linux/amd64", "expected_tree_sha": FIXTURE_TREE,
        "source_byte_limit": 64 * 1024 * 1024, "project_option_policy": POLICY,
        "baseline_execution": {
            "schema": "nico.cpp-baseline-execution.v2", "profile": "cpp-baseline-qualification-v1",
            "freeze_compilation_database": "after_configuration_before_build",
            "build_seconds": 1200, "test_seconds": 720, "test_case_seconds": 180, "parallel": 4,
        },
        "capabilities": {
            "capture_generated_context": True, "project_compiler_evidence": True, "project_static_analysis": True,
            "extended_compiler_budget": True, "compiler_environment": True,
        },
        "runtime_scope": ctest_sanitizer_scope(),
    }
    return validate_contract({
        "profile": PROFILE, "tool_version": "2.17.1", "image_digest": image, "configuration": configuration,
        "targets": {}, "limits": {"max_attempts": 1, "wall_seconds": maximum_wall_seconds(SCHEMA_V4),
                                   "lease_seconds": 300}, "max_receipt_bytes": 8 * 1024 * 1024,
    })


def owned_source(root, image):
    """Return a fixture contract, its loopback-only acquisition function and original file inventory."""
    root = Path(root)
    source = root / "owned-cmake-source"
    hashes = fixture(source, negative=False, static_diagnostic=False, compiler_environment=True)
    if sha256(canonical_bytes(hashes)).hexdigest() != FIXTURE_POPULATION:
        raise ValueError("owned_source_population_changed")
    contents = {name: (source / name).read_bytes() for name in hashes}
    objects = root / "owned-cmake-objects.git"
    objects.mkdir(mode=0o700)
    env = _git_environment(root)
    env.update(GIT_AUTHOR_NAME="NICO owned fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
               GIT_COMMITTER_NAME="NICO owned fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
               GIT_AUTHOR_DATE="2026-09-22T00:00:00+00:00", GIT_COMMITTER_DATE="2026-09-22T00:00:00+00:00")

    def git(*args, data=None):
        return subprocess.run(["git", *args], cwd=objects, env=env, input=data,
                              capture_output=True, check=True, timeout=10).stdout.strip().decode()

    git("init", "--bare", ".")
    tree = write_fixture_tree(git, {name: raw.decode() for name, raw in contents.items()})
    revision = git("commit-tree", tree, data=b"Owned CMake integration fixture\n")
    if tree != FIXTURE_TREE or revision != FIXTURE_COMMIT:
        raise ValueError("owned_source_git_identity_changed")

    repo = FORM["repository"]
    api = f"https://api.github.com/repos/{repo}/git/"
    responses = {api + "commits/" + revision: canonical_bytes({"sha": revision, "tree": {"sha": tree}})}
    entries = []
    for name, raw in contents.items():
        oid = git("rev-parse", revision + ":" + name)
        entries.append({"path": name, "type": "blob", "mode": "100644", "sha": oid, "size": len(raw)})
        responses[f"https://raw.githubusercontent.com/{repo}/{revision}/" + quote(name, safe="/")] = raw
    responses[api + "trees/" + tree + "?recursive=1"] = canonical_bytes({"sha": tree, "truncated": False, "tree": entries})

    def download(url, destination, *, limit, checkpoint, deadline):
        checkpoint()
        raw = responses.get(url)
        if raw is None or len(raw) > limit or monotonic() >= deadline:
            raise ValueError("owned_source_request_out_of_scope")
        destination.write_bytes(raw)

    contract = _contract(image)
    contract_digest = sha256(canonical_bytes(contract)).hexdigest()

    def acquire(job, destination, checkpoint):
        identity = job["identity"]
        if (identity.get("repository_id") != repo or identity.get("revision") != revision
                or image != IMAGE_CONFIG
                or identity.get("contract_sha256") != contract_digest
                or sha256(canonical_bytes(job["contract"])).hexdigest() != contract_digest):
            raise ValueError("owned_source_job_mismatch")
        verified_image = provision_image(image, IMAGE_MANIFEST, "BoneManTGRM/NICO", destination, checkpoint)
        materialized, evidence = acquire_public_github_inputs(job, destination, checkpoint, download=download)
        if (evidence["schema"] != "nico.github_https_tree_materialization.v2" or evidence["inputs"] != hashes
                or evidence["population_sha256"] != FIXTURE_POPULATION or evidence["excluded_entries"]):
            raise ValueError("owned_source_acquisition_mismatch")
        return materialized, {**evidence, **verified_image}

    return contract, acquire, sorted(hashes)
