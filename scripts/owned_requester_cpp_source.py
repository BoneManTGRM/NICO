"""Materialize pinned NICO-owned CMake controls through the ordinary source adapter."""
from hashlib import sha256
from pathlib import Path
import subprocess
from time import monotonic
from typing import NamedTuple
from urllib.parse import quote

from nico.assessment_cpp_configure_first_contract import SCHEMA_V4
from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE, configure_first_contract
from nico.assessment_cpp_release_binding import release_binding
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


class FixtureIdentity(NamedTuple):
    commit: str
    tree: str
    population: str


FIXTURES = {
    "cpp-only": FixtureIdentity(FIXTURE_COMMIT, FIXTURE_TREE, FIXTURE_POPULATION),
    "c-only": FixtureIdentity(
        "21b2d91744f590d37b4e8d09e97876de4adfdbbe",
        "7cf3aac16c7b6cb4858561fcde5f73a5d7669a52",
        "1a30fba5d8b7cbbbe90a8fc5479c95a0cdac53b6ad684b1c96ea5ea3f2229e86",
    ),
    "mixed": FixtureIdentity(
        "05589687c036ed33d61868b4433038c1ec91e556",
        "cec4611a45f698b413e61e7d03213caeaed96336",
        "8d207a66bb3ef028ea3e6df9b717e744fc6b700d424f4434c0742df3467e38b8",
    ),
}


def _control_inputs(source, variant):
    if variant == "cpp-only":
        return fixture(source, negative=False, static_diagnostic=False, compiler_environment=True)

    mixed = variant == "mixed"
    main = "main.cpp" if mixed else "main.c"
    contents = {
        "CMakeLists.txt": (
            "cmake_minimum_required(VERSION 3.22)\n"
            f"project(nico_owned_control LANGUAGES {'C CXX' if mixed else 'C'})\n"
            'option(BUILD_TESTS "Owned native test" ON)\n'
            f"add_executable(control {main} helper.c)\n"
            "if(BUILD_TESTS)\n  enable_testing()\n  add_test(NAME owned_control COMMAND control)\nendif()\n"
        ),
        "helper.c": ('#include "control.h"\n'
                     'int control_read(unsigned index) {\n'
                     '    const volatile int values[2] = {41, 42};\n'
                     '    return values[index & 1u];\n}\n'),
        "control.h": ('#ifdef __cplusplus\nextern "C"\n#endif\nint control_read(unsigned index);\n'),
        main: ('#include "control.h"\nint main(void) { return control_read(1u) == 42 ? 0 : 1; }\n'),
        "unbuilt_sample.c": "int unbuilt_sample(void) { return 0; }\n",
    }
    source.mkdir()
    for name, value in contents.items():
        (source / name).write_bytes(value.encode("ascii"))
    return {name: sha256((source / name).read_bytes()).hexdigest() for name in sorted(contents)}


def fixture_release_settings(release, image):
    """Synthetic loopback settings only. They confer no production authority."""
    from tests.cpp_release_fixture import retrieval_settings

    settings = {
        "NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE": release,
        "NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID": image,
        "NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID": "1",
        "NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256": sha256(b"owned loopback fixture").hexdigest(),
    }
    return settings | retrieval_settings(settings, manifest=IMAGE_MANIFEST)


def fixture_claim_settings(release, image):
    # Only the local claim verifier receives these flags, never os.environ.
    return {
        **fixture_release_settings(release, image),
        "NICO_CPP_CONFIGURE_FIRST_ENABLED": REQUESTER_CTEST_MODE,
        "NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED": "1",
    }


def _contract(image, tree=FIXTURE_TREE, *, worker_release=None):
    return validate_contract(configure_first_contract(SCHEMA_V4, tree, image, worker_release=worker_release))


def owned_source(root, image, *, variant="cpp-only", release=None):
    """Return a fixture contract, its loopback-only acquisition function and original file inventory."""
    if variant not in FIXTURES:
        raise ValueError("owned_source_variant_invalid")
    expected = FIXTURES[variant]
    root = Path(root)
    source = root / "owned-cmake-source"
    hashes = _control_inputs(source, variant)
    if sha256(canonical_bytes(hashes)).hexdigest() != expected.population:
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
    if tree != expected.tree or revision != expected.commit:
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

    binding = None
    if release is not None:
        binding = release_binding(fixture_release_settings(release, image), release)
        if binding is None:
            raise ValueError("owned_source_release_mismatch")
    contract = _contract(image, tree, worker_release=binding)
    contract_digest = sha256(canonical_bytes(contract)).hexdigest()

    def acquire(job, destination, checkpoint):
        identity = job["identity"]
        if (identity.get("repository_id") != repo or identity.get("revision") != revision
                or (release is not None and identity.get("release_revision") != release)
                or image != IMAGE_CONFIG
                or identity.get("contract_sha256") != contract_digest
                or sha256(canonical_bytes(job["contract"])).hexdigest() != contract_digest):
            raise ValueError("owned_source_job_mismatch")
        verified_image = provision_image(image, IMAGE_MANIFEST, "BoneManTGRM/NICO", destination, checkpoint)
        materialized, evidence = acquire_public_github_inputs(job, destination, checkpoint, download=download)
        if (evidence["schema"] != "nico.github_https_tree_materialization.v2" or evidence["inputs"] != hashes
                or evidence["population_sha256"] != expected.population or evidence["excluded_entries"]):
            raise ValueError("owned_source_acquisition_mismatch")
        return materialized, {**evidence, **verified_image}

    return contract, acquire, sorted(hashes)
