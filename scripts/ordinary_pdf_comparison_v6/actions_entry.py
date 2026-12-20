"""Release replay for shard zero; the one exact push is authorized outside CI."""
import json
import os
from pathlib import Path
import sys
from time import monotonic

# No project module is imported before Python isolated startup. This single
# directory is the immutable release code from the reviewed Git tree.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from route_admission import checked_source
from source_export import PINS, pinned_manifest
from stage_b import launch_stage_b


class _OneWorkflow:
    def __init__(self, checked_ref, env):
        self.ref = checked_ref
        self.env = env
        self.launch_sha = env["GITHUB_SHA"]
        self.deadline = monotonic() + 660
        # External operator verifies the explicitly approved SHA before pushing.
        # This only binds later job effects to the admitted one-shot event;
        # never use this receipt itself as owner approval or merge proof.
        self.tree = checked_source(self.ref, self.env, self.launch_sha)

    def require_current(self, role, mode):
        if monotonic() >= self.deadline or role not in (*PINS, "current") or mode not in {"baseline", "structural"}:
            raise ValueError("comparison-workflow-scope")
        if self.env["NICO_OBSERVED_QT_TREE"] != self.tree:
            raise ValueError("comparison-workflow-mutable-tree")


def main():
    try:
        env = dict(os.environ)
        workspace = Path(env["GITHUB_WORKSPACE"]).resolve(strict=True)
        root = workspace / ".nico-v6-source"
        drivers = root / "scripts" / "ordinary_pdf_comparison_v6"
        paths = {role: workspace / (".nico-v6-control-" + role) for role in PINS}
        paths["current"] = root
        lease = _OneWorkflow(root, env)
        # Validate all three exact source identities before public dependency
        # retrieval or container creation. Exports revalidate them at use.
        for role, path in paths.items():
            pinned_manifest(path, role, lease)
        # Driver pins are frozen separately in the reviewed release tree.
        hashes = json.loads((drivers / "driver-pins.json").read_text(encoding="ascii"))
        result = launch_stage_b(lease=lease, approved_sha=lease.launch_sha,
                                driver_hashes=hashes, environment=env,
                                checked_ref=root, source_checkouts=paths,
                                driver_source=drivers)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        return 0 if result.get("status") == "compared" else 1
    except Exception:
        print('{"status":"held","stage":"actions-entry"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
