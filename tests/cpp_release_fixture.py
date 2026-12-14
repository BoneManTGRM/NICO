"""Inert deployment inputs for isolated requester controls only."""
import hashlib
import json


def retrieval_settings(env, *, manifest=None):
    prefix = "NICO_CPP_CONFIGURE_FIRST_"
    source = env[prefix + "QUALIFIED_RELEASE"]
    tree = env.get(prefix + "QUALIFIED_TREE_SHA", "7" * 40)
    run = int(env[prefix + "QUALIFICATION_RUN_ID"])
    registry = "ghcr.io/bonemantgrm/nico/assessment-cppcheck"
    receipt = {
        "schema": "nico.full-project-image-retrieval.v1",
        "workflow_ref": "BoneManTGRM/NICO/.github/workflows/cpp-full-project-publication.yml@refs/heads/main",
        "qualification_workflow_ref": "BoneManTGRM/NICO/.github/workflows/cpp-full-project-release.yml@refs/heads/main",
        "retrieval_workflow_ref": "BoneManTGRM/NICO/.github/workflows/cpp-full-project-retrieval.yml@refs/heads/main",
        "qualification_run_id": run, "publication_run_id": 12 if run != 12 else 13,
        "retrieval_run_id": 14 if run != 14 else 15,
        "qualification_run_attempt": 1, "publication_run_attempt": 1, "retrieval_run_attempt": 1,
        "qualification_artifact_id": 56, "publication_artifact_id": 57, "source_tree_sha": tree,
        "qualification_artifact_sha256": env[prefix + "QUALIFICATION_ARTIFACT_SHA256"],
        "publication_artifact_sha256": "3" * 64, "publication_sha256": "4" * 64,
        "source_sha": source, "controller_source_sha": source,
        "image_manifest": manifest or registry + "@sha256:" + "d" * 64,
        "image_config_id": env[prefix + "IMAGE_CONFIG_ID"],
        "full_project_collection_sha256": "1" * 64, "recipe_sha256": "2" * 64,
        "handoff_sha256": "b" * 64, "destination_tag": registry + ":handoff-" + "b" * 64,
        "state": "published_and_retrieved", "registry_published": True, "image_pull_verified": True,
        "production_qualified": False, "anonymous_pull_verified": False,
        "registry_access_mode": "actions_package_token", "anonymous_token_http_status": 403,
        "failure_stage": None, "error_code": None,
    }
    raw = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    return {prefix + "RETRIEVAL_JSON": raw, prefix + "QUALIFIED_TREE_SHA": tree,
            prefix + "RETRIEVAL_SHA256": hashlib.sha256((raw + "\n").encode()).hexdigest()}
