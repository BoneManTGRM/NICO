"""Print one bounded prepare-only result; never authorize an assessment."""
import json
import os
from pathlib import Path
import re
import sys

NAMES = {"cache-life.d.ts", "root-params.d.ts", "routes.d.ts", "validator.ts"}
def check(condition):
    if not condition:
        raise ValueError("unverified_typegen_summary")
def hexstr(value, digits):
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{digits}}}", value) is not None
def main(path):
    result = Path(path) / "typegen-draft-inventory.json"
    check(result.resolve(strict=True) == result and result.is_file() and 0 < result.stat().st_size <= 4096)
    draft = json.loads(result.read_bytes())
    generated = draft.get("generated")
    check(draft.get("schema") == "nico.typegen-draft-only.v1"
          and draft.get("commit") == "faaa10b037eb58e4175561b96dadf0d929764df4"
          and draft.get("tree") == "2b34a0dcd034e872c21142b4c742b63e80c08714"
          and draft.get("source_stage_sha256") == "95d70649d89920d2076cc59d027ebe602d8b68b8e781915015a120350c85389f"
          and draft.get("node_sha256") == "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
          and draft.get("next_version") == "16.3.5" and type(generated) is dict
          and set(generated) == NAMES and all(hexstr(v, 64) for v in generated.values()))
    run, sha, definition = (os.environ[k] for k in ("GITHUB_RUN_ID", "GITHUB_SHA", "GITHUB_WORKFLOW_SHA"))
    check(re.fullmatch(r"[1-9][0-9]{0,19}", run) and hexstr(sha, 40) and definition == sha
          and os.environ.get("GITHUB_RUN_ATTEMPT") == "1")
    print(json.dumps({"schema":"nico.typegen-preparation-only.v1","commit":draft["commit"],"tree":draft["tree"],
                      "node_sha256":draft["node_sha256"],"generated":generated,"producer_sha":sha,
                      "workflow_sha":definition,"run_id":run,"run_attempt":"1","assessment_executed":False},
                     sort_keys=True,separators=(",",":")))
if __name__ == "__main__":
    try:
        check(len(sys.argv) == 2)
        main(sys.argv[1])
    except (OSError, KeyError, ValueError, TypeError):
        raise SystemExit("Owned typegen summary did not qualify") from None
