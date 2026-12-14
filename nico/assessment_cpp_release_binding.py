"""Read a protected, independently pinned full-project verification.json.

The digest covers the retained canonical file including its trailing LF. A
settings match establishes configuration only. Activation and verification of
the successful Actions run remain release-owner decisions.
"""
import hashlib
import json
import re

QUALIFICATION_WORKFLOW = "BoneManTGRM/NICO/.github/workflows/cpp-full-project-release.yml@refs/heads/main"
WORKFLOW = "BoneManTGRM/NICO/.github/workflows/cpp-full-project-publication.yml@refs/heads/main"
RETRIEVAL_WORKFLOW = "BoneManTGRM/NICO/.github/workflows/cpp-full-project-retrieval.yml@refs/heads/main"
REGISTRY = "ghcr.io/bonemantgrm/nico/assessment-cppcheck"
PREFIX = "NICO_CPP_CONFIGURE_FIRST_"


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _distinct_ids(*values):
    return (all(type(value) is int and 0 < value < 10**20 for value in values)
            and len(set(values)) == len(values))


def _first_attempts(receipt):
    for stage in ("qualification", "publication", "retrieval"):
        attempt = receipt.get(stage + "_run_attempt")
        if type(attempt) is not int or attempt != 1:
            return False
    return True


def release_binding(environ, release_revision):
    """Return only immutable execution identities. Never accept a lean pull."""
    raw = environ.get(PREFIX + "RETRIEVAL_JSON")
    if not isinstance(raw, str) or not 0 < len(raw) <= 8192 or not raw.isascii():
        return None
    try:
        receipt = json.loads(raw)
        canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, RecursionError):
        return None
    if not isinstance(receipt, dict) or raw not in (canonical, canonical + "\n"):
        return None
    retrieval_sha256 = hashlib.sha256((canonical + "\n").encode()).hexdigest()
    if retrieval_sha256 != environ.get(PREFIX + "RETRIEVAL_SHA256"):
        return None
    tree = receipt.get("source_tree_sha")
    run = receipt.get("qualification_run_id")
    artifact = receipt.get("qualification_artifact_sha256")
    manifest = receipt.get("image_manifest")
    config = receipt.get("image_config_id")
    if (receipt.get("schema") != "nico.full-project-image-retrieval.v1"
            or receipt.get("workflow_ref") != WORKFLOW
            or receipt.get("qualification_workflow_ref") != QUALIFICATION_WORKFLOW
            or receipt.get("retrieval_workflow_ref") != RETRIEVAL_WORKFLOW
            or not _first_attempts(receipt)
            or not _distinct_ids(run, receipt.get("publication_run_id"), receipt.get("retrieval_run_id"))
            or not _distinct_ids(receipt.get("qualification_artifact_id"), receipt.get("publication_artifact_id"))
            or not _matches("[0-9a-f]{40}", release_revision)
            or release_revision != environ.get(PREFIX + "QUALIFIED_RELEASE")
            or release_revision != receipt.get("source_sha")
            or release_revision != receipt.get("controller_source_sha")
            or not _matches("[0-9a-f]{40}", tree)
            or tree != environ.get(PREFIX + "QUALIFIED_TREE_SHA")
            or str(run) != environ.get(PREFIX + "QUALIFICATION_RUN_ID")
            or artifact != environ.get(PREFIX + "QUALIFICATION_ARTIFACT_SHA256")
            or not all(_matches("[0-9a-f]{64}", receipt.get(key)) for key in (
                "qualification_artifact_sha256", "publication_artifact_sha256",
                "publication_sha256", "full_project_collection_sha256",
                "handoff_sha256", "recipe_sha256"))
            or receipt.get("destination_tag") != REGISTRY + ":handoff-" + receipt["handoff_sha256"]
            or not _matches(re.escape(REGISTRY) + "@sha256:[0-9a-f]{64}", manifest)
            or not _matches("sha256:[0-9a-f]{64}", config)
            or config != environ.get(PREFIX + "IMAGE_CONFIG_ID")
            or receipt.get("state") != "published_and_retrieved"
            or receipt.get("registry_published") is not True or receipt.get("image_pull_verified") is not True
            or receipt.get("production_qualified") is not False
            or receipt.get("registry_access_mode") not in ("anonymous", "actions_package_token")
            or receipt.get("anonymous_pull_verified") is not (receipt["registry_access_mode"] == "anonymous")
            or receipt.get("failure_stage", "") is not None or receipt.get("error_code", "") is not None):
        return None
    # The receipt digest binds all three runs and both artifacts across
    # retries and new issuance without duplicating the protected settings.
    return {"source_sha": release_revision, "source_tree_sha": tree, "retrieval_sha256": retrieval_sha256,
            "image_manifest": manifest, "image_config_id": config,
            "qualification_run_id": run, "qualification_artifact_sha256": artifact}
