"""Materialize pinned NICO-owned CMake controls through the ordinary source adapter."""
from hashlib import sha256
from pathlib import Path
import subprocess
from time import monotonic
from typing import NamedTuple
from urllib.parse import quote

from nico.assessment_cpp_configure_first_contract import SCHEMA_V4
from nico.assessment_cpp_production_selection import configure_first_contract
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
        "6ad3e03584ba0df2e10ea484134c74e358ec374e",
        "4470e87381de5c044425474e286fbf66096691e4",
        "9e23732e34b4ce8ca900a2374187196f8450d4cba5503ae609aceb0e9e159809",
    ),
    "mixed": FixtureIdentity(
        "2adc7c46727d16dbf2d4ac9c25e4051bdc3792e8",
        "7fbf0f7f14bd2aa1b77d478ed07c2aae5edee66c",
        "01e8312575106c8b35b86d255c62a71587fd37670a441ab1a1c708708237ec31",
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
                     '    volatile int values[2] = {41, 42};\n'
                     '    return values[index & 1u];\n}\n'),
        "control.h": ('#ifdef __cplusplus\nextern "C"\n#endif\nint control_read(unsigned index);\n'),
        main: ('#include "control.h"\nint main(void) { return control_read(1u) == 42 ? 0 : 1; }\n'),
        "unbuilt_sample.c": "int unbuilt_sample(void) { return 0; }\n",
    }
    source.mkdir()
    for name, value in contents.items():
        (source / name).write_bytes(value.encode("ascii"))
    return {name: sha256((source / name).read_bytes()).hexdigest() for name in sorted(contents)}


def _contract(image, tree=FIXTURE_TREE):
    return validate_contract(configure_first_contract(SCHEMA_V4, tree, image))


def owned_source(root, image, *, variant="cpp-only"):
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

    contract = _contract(image, tree)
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
                or evidence["population_sha256"] != expected.population or evidence["excluded_entries"]):
            raise ValueError("owned_source_acquisition_mismatch")
        return materialized, {**evidence, **verified_image}

    return contract, acquire, sorted(hashes)
