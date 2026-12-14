"""Read a protected, independently pinned full-project verification.json.

The digest covers the retained canonical file including its trailing LF. A
settings match establishes configuration only. Activation and verification of
the successful Actions run remain release-owner decisions.
"""
import hashlib
import json
import re

WORKFLOW = "BoneManTGRM/NICO/.github/workflows/cpp-full-project-release.yml@refs/heads/main"
REGISTRY = "ghcr.io/bonemantgrm/nico/assessment-cppcheck"
PREFIX = "NICO_CPP_CONFIGURE_FIRST_"


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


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
    if hashlib.sha256((canonical + "\n").encode()).hexdigest() != environ.get(PREFIX + "RETRIEVAL_SHA256"):
        return None
    run = receipt.get("qualification_run_id")
    artifact = receipt.get("qualification_artifact_sha256")
    manifest = receipt.get("image_manifest")
    config = receipt.get("image_config_id")
    if (receipt.get("schema") != "nico.full-project-image-retrieval.v1"
            or receipt.get("workflow_ref") != WORKFLOW
            or not _matches("[0-9a-f]{40}", release_revision)
            or release_revision != environ.get(PREFIX + "QUALIFIED_RELEASE")
            or release_revision != receipt.get("source_sha")
            or release_revision != receipt.get("controller_source_sha")
            or type(run) is not int or not 0 < run < 10**20
            or str(run) != environ.get(PREFIX + "QUALIFICATION_RUN_ID")
            or artifact != environ.get(PREFIX + "QUALIFICATION_ARTIFACT_SHA256")
            or not all(_matches("[0-9a-f]{64}", receipt.get(key)) for key in (
                "qualification_artifact_sha256", "full_project_collection_sha256",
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
    return {"source_sha": release_revision, "image_manifest": manifest, "image_config_id": config,
            "qualification_run_id": run, "qualification_artifact_sha256": artifact}
