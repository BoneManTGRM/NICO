"""Execute the existing publisher only after the exact Actions owner review."""
import json
import os
from pathlib import Path

from scripts.authorize_retained_cpp_image import authorize
from scripts.promote_cpp_worker_image import DESTINATION, publish_image
from scripts.stage_exact_native_image import FIXED_SCOPE


def main():
    try:
        approval = authorize(os.environ)
        token = os.environ.pop("NICO_RETAINED_REGISTRY_TOKEN", "")
        directory = Path("staged-native-image")
        staged = json.loads((directory / "ready-for-authorized-publisher.json").read_bytes())
        if (
            approval["destination"] != DESTINATION
            or approval["source_sha"] != FIXED_SCOPE["source_sha"]
            or approval["handoff_sha256"] != FIXED_SCOPE["handoff_sha256"]
            or approval["artifact_id"] != staged.get("source_artifact_id")
            or approval["source_run_id"] != staged.get("source_run_id")
            or any(staged.get(k) != v for k, v in FIXED_SCOPE.items())
            or staged.get("staged") is not True
            or staged.get("publication_authorized") is not False
            or staged.get("production_qualified") is not False
        ):
            raise ValueError("approved_promotion_scope_mismatch")
        result = publish_image(
            directory, approval["handoff_sha256"], "docker/assessment-cppcheck.Dockerfile",
            "retained-publication", registry_token=token,
        )
        print(json.dumps({k: result[k] for k in ("state", "registry_published", "production_qualified")}))
        return 0 if result["registry_published"] is True and result["image_manifest"] else 1
    except Exception:
        # Neither provider responses nor raw Docker output may enter job logs.
        print("Retained-image publication did not produce a verified manifest; inspect its receipt before any retry.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
