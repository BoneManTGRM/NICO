"""Draft: identify one exact Ordinary release for owned Qt with full build checks."""
import json
import os
import re
import subprocess
from pathlib import Path

BASE = 'bb832500af802c18477fbc24eb6577930008a257'
PRODUCT_ENTRIES = {'nico/comprehensive_authoritative_scanner_truth_v62.py': '100644 blob 6cd262fb92ee3f7fd87ad9d4e3f854ceea867aca', 'nico/comprehensive_spanish_canonical_report_v87.py': '100644 blob 2ed48a55b568d850066e388874fd461fdff65a34', 'nico/phase14_analyzer_evidence_v1.py': '100644 blob 3e27719b6fe26cd9d3ed5090e96b3dbcd5764262', 'nico/phase15_production_integration_v1.py': '100644 blob afd6011f1776f8e8bfd607639770df61538ef006', 'tests/test_client_report_completion_v2.py': '100644 blob 091ec1c5f4d96333c8d5f808e2fa4162f2f58b6e', 'tests/test_comprehensive_authoritative_scanner_truth_v62.py': '100644 blob 96690aa96d534c50129c8e7d928c28bde8de2ef8', 'tests/test_comprehensive_same_run_locale_report_v1.py': '100644 blob c67d984abd06db5c20c17dcfaec2ed515c9e6ddf', 'tests/test_phase15_production_integration_v1.py': '100644 blob 988e050a857f511ad95d4e2091380933ce322bf2', 'tests/test_spanish_final_pdf_text_bounds_v1.py': '100644 blob cb8888dfce7aa5c5da718a09903624aa505b8aed', 'tests/test_v2_premium_report_renderer.py': '100644 blob 752b4f56b5827ccc5600d4ed6a3e95c46428f170'}
PRODUCT_ENTRIES["tests/test_owned_ci_receipts.py"] = "100644 blob e909ce11693014c951dbe1bab93ef87dd0ed4e14"
PRODUCT_ENTRIES["tests/test_spanish_canonical_report_parity_v87.py"] = "100644 blob ee6c1b6185db699dd373d7180087267cb62ee70e"
PRODUCT_ENTRIES["vercel.json"] = "100644 blob 2997d3127d2d964ca2d1ca43a876d3e966b7d799"
PRODUCT_ENTRIES["apps/web/vercel.json"] = "100644 blob 27f58e0768bced5a4548b64b069c24bd75de9682"
PRODUCT_ENTRIES["scripts/ordinary_small_pdf_structure_probe.py"] = "100644 blob ea31e678985cdd7a5aeff426913bb065b68023de"
PRODUCT_ENTRIES['scripts/ordinary_pdf_runtime_preflight_v5.py'] = "100644 blob 11d487be24fd6745bff918e19bfae6388769639c"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/actions_entry.py"] = "100644 blob 73cd58f1727d8e2044ec6337722a1a0008ce71cb"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/controller.py"] = "100644 blob 7a5e2347e5c04a18dcc5908999afd9b89817c811"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/driver-pins.json"] = "100644 blob 70d2270e42e21995dc591840efe72c7aa52c8ae2"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/guarded_launcher.py"] = "100644 blob 2ba473cd510f5ab1745af974780c9f335360b9c3"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/image_inventory.py"] = "100644 blob f81236f1f70dd7218af41a6a2c8a6b5633373bce"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/pinned_inputs.py"] = "100644 blob cd3aa03beb22b527e79db5a412ffe4c9bb2bca30"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/python_materialize.py"] = "100644 blob dd4a9433979e489314e5b097e3f4973397a628b5"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/reduce_reports.py"] = "100644 blob 8c1171d837b5805ec327d7e3c36c6e05887cdd17"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/render_child.py"] = "100644 blob 40aadd9f53092af90f3030aafac097856764b32b"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/route_admission.py"] = "100644 blob 43457524d19419640e3ff78d292ce5fe472a1fa1"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/runtime_receipt.py"] = "100644 blob e152ae1d5ef53cb7f102d2585f3b43d0d6212c6e"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/source_export.py"] = "100644 blob 726e87599ce6d40700113a231cfe3151e3d7181e"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/stage_b.py"] = "100644 blob 16ff4e518e07d2f436004b95cd548ee802095858"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/toolcache_stage.py"] = "100644 blob 72b6b3ed6601ee54109101ee4f778e2d2dcd59eb"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/wheel_materialize.py"] = "100644 blob 8fb39d2f6e6ce1a42536466add5ffaa90d194383"
PRODUCT_ENTRIES["scripts/ordinary_pdf_comparison_v6/wheel_pins.py"] = "100644 blob 1a3cc98544cf78466222897ac0093b8a43314f60"
CONTROLS = {".github/workflows/nico-ci.yml", "scripts/ordinary_release_fixture_scope.py"}
MAIN = "refs/heads/main"
PROMOTION = "release/ordinary-production-promotion"

REVIEW = "release/ordinary-production-promotion-v16-sqlite-comparison"

def first_review_event(kind, attempt):
    return kind == "push" and attempt == "1"

def git(*args):
    return subprocess.check_output(["git", *args], timeout=20,
                                   env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"})

def release_only():
    kind = os.environ.get("GITHUB_EVENT_NAME")
    ref = os.environ.get("GITHUB_REF")
    repo = os.environ.get("GITHUB_REPOSITORY")
    head_ref = os.environ.get("GITHUB_HEAD_REF")
    review = ref == "refs/heads/" + REVIEW
    # This diagnostic branch must never run as a PR, main push, or rerun.
    if not review or head_ref or not first_review_event(kind, os.environ.get("GITHUB_RUN_ATTEMPT")):
        raise SystemExit("Private review requires its first branch push.")
    promotion_push = review or ref == "refs/heads/" + PROMOTION
    promotion_pr = kind == "pull_request" and head_ref == PROMOTION
    main_push = kind == "push" and ref == MAIN
    if not (promotion_push or promotion_pr or main_push):
        return False
    e = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    head = git("rev-parse", "HEAD").decode().strip()
    before = e.get("before")
    oid = lambda x: isinstance(x, str) and bool(re.fullmatch(r"[0-9a-f]{40}", x)) and x != "0" * 40
    if repo != "BoneManTGRM/NICO" or not oid(head):
        raise SystemExit("Unverified release repository or object.")
    if promotion_pr:
        pr = e["pull_request"]
        target = pr["base"]
        source = pr["head"]
        if (e.get("action") not in ("opened", "reopened", "synchronize")
            or target["ref"] != "main" or target["sha"] != BASE or source["ref"] != PROMOTION
            or source["sha"] != head or target["repo"]["full_name"] != repo
            or source["repo"]["full_name"] != repo):
            raise SystemExit("Unverified promotion pull request.")
        before = BASE
    elif promotion_push:
        if (kind != "push" or e.get("ref") != ref or before != "0" * 40
            or e.get("created") is not True or e.get("deleted") is not False
            or e.get("forced") is not False or e.get("after") != head
            or head != os.environ.get("GITHUB_SHA")):
            raise SystemExit("Unverified first release push.")
        before = BASE
    elif (e.get("ref") != MAIN or e.get("after") != head or head != os.environ.get("GITHUB_SHA")
          or e.get("created") is not False or e.get("deleted") is not False
          or e.get("forced") is not False or not oid(before) or before == head):
        raise SystemExit("Unverified main push; corpus routing refused.")
    if promotion_pr or promotion_push:
        parents = [line[7:].decode() for line in git("cat-file", "commit", head).split(b"\n\n", 1)[0].splitlines() if line.startswith(b"parent ")]
        if parents != [BASE]:
            raise SystemExit("Wrong release parent.")
    git("merge-base", "--is-ancestor", before, head)
    raw_paths = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", before, head)
    changed = {os.fsdecode(x) for x in raw_paths.split(b"\0") if x}
    if before != BASE:
        if changed & CONTROLS:
            raise SystemExit("Unexpected release-control change; re-commission the route.")
        return False
    if changed != (PRODUCT_ENTRIES.keys() | CONTROLS):
        raise SystemExit("Unexpected release diff; corpus routing refused.")
    for path, expected in PRODUCT_ENTRIES.items():
        entry = git("ls-tree", head, "--", path).decode().split("\t", 1)[0]
        if entry != expected:
            raise SystemExit("Wrong release blob or mode: " + path)
    return True

if __name__ == "__main__":
    print("true" if release_only() else "false")
