"""Check the C-family requester fixtures' review workload with pinned Cppcheck."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from nico.assessment_cpp_project_static import CHECKS, TOOL_VERSION
from nico.cppcheck_native_output import parse_native
from scripts.owned_requester_cpp_source import IMAGE_CONFIG, owned_source


def _execute(command):
    result = subprocess.run(command, capture_output=True, timeout=120)
    if result.returncode:
        raise ValueError("owned_cppcheck_review_tool_failed")
    return result.stdout.decode("utf-8")


def scan_contexts(cppcheck: Path, database: Path, source: Path, output: Path) -> list[dict]:
    """Review the two compiled members of the C-only or mixed owned fixture."""
    findings = []
    members = set()
    for index, row in enumerate(json.loads(database.read_bytes())):
        member = Path(row["file"]).resolve().relative_to(source).as_posix()
        per_unit = output / f"context-{index}.json"
        xml = output / f"context-{index}.xml"
        per_unit.write_text(json.dumps([row]), encoding="utf-8")
        progress = _execute([cppcheck, "--xml", "--enable=" + CHECKS, "--check-level=exhaustive",
                             "--max-configs=1", "--platform=unix64", "-j1", "--project=" + str(per_unit),
                             "--output-file=" + str(xml)])
        rows, limits, observed = parse_native(xml.read_text(encoding="utf-8"), progress, [member],
                                             version=TOOL_VERSION, source_prefix=str(source) + "/")
        if (member in members or observed != [member] or not limits
                or any(item["rule_id"] != "checkersReport" for item in limits)):
            raise ValueError("owned_cppcheck_review_context_incomplete")
        members.add(member)
        findings.extend(rows)
    if members not in ({"main.c", "helper.c"}, {"main.cpp", "helper.c"}):
        raise ValueError("owned_cppcheck_review_wrong_members")
    return findings


def qualify(cppcheck, cmake):
    cppcheck = Path(cppcheck).resolve(strict=True)
    if _execute([cppcheck, "--version"]).strip() != "Cppcheck " + TOOL_VERSION:
        raise ValueError("owned_cppcheck_review_tool_version")
    with tempfile.TemporaryDirectory(prefix="nico-owned-cppcheck-review-") as temporary:
        for variant in ("c-only", "mixed"):
            work = Path(temporary) / variant
            work.mkdir()
            owned_source(work, IMAGE_CONFIG, variant=variant)
            source = work / "owned-cmake-source"
            build = work / "build"
            _execute([cmake, "-S", source, "-B", build, "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"])
            database = build / "compile_commands.json"
            if scan_contexts(cppcheck, database, source, work):
                raise ValueError("owned_cppcheck_review_work_present")

            # Change an authenticated positive copy only after its clean run.
            # The original candidate must reach the actual parser with its severity.
            helper = source / "helper.c"
            original = helper.read_bytes()
            if original.count(b"const volatile int values[2]") != 1:
                raise ValueError("owned_cppcheck_review_counterfactual_unavailable")
            helper.write_bytes(original.replace(b"const volatile int values[2]", b"volatile int values[2]"))
            negative = scan_contexts(cppcheck, database, source, work)
            if [(r["path"], r["rule_id"], r["native_severity"], r["classification"]) for r in negative] != [
                ("helper.c", "constVariable", "style", "review_required_candidate")
            ]:
                raise ValueError("owned_cppcheck_review_counterfactual_failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cppcheck")
    parser.add_argument("--cmake", default="cmake")
    args = parser.parse_args()
    qualify(args.cppcheck, args.cmake)
    print("Owned C-only and mixed inputs had zero review candidates; both negative controls retained one.")
