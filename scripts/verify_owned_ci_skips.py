"""Reject unexpected skips in the general CI shards for the owned qualification."""

from __future__ import annotations

import ast
import hashlib
import os
import stat
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET


# These cases are collected by the general shards but explicitly commissioned
# in different workflows. A skip here cannot satisfy those separate checks.
SEPARATE_PROOFS = {
    ("test_requester_worker_recovery", "test_scanner_queue_ack_loss_claims_one_execution_for_the_same_scope"):
        "requires the existing disposable PostgreSQL proof",
    ("test_requester_pilot_postgres", "test_private_pilot_two_workers_with_real_postgres"):
        "requires the opt-in disposable PostgreSQL fixture",
    ("test_scanner_live_contracts", "test_real_binaries_use_final_bootstrap_on_synthetic_dependency"):
        "requires pinned binaries and bounded network fixture",
    ("test_scanner_live_contracts", "test_real_gitlab_checkout_and_scanners_use_complete_immutable_ancestry"):
        "separate approved GitLab integration",
    ("test_mobile_visibility_lifecycle_proof_v1", "test_installed_headed_chromium_observes_real_browser_visibility"):
        "Headed Chromium proof mode is enabled by the production workflow",
    ("test_mobile_visibility_lifecycle_proof_v1", "test_installed_webkit_observes_real_browser_visibility"):
        "Prepared WebKit proof mode is enabled by the iOS workflow",
    ("test_nico_ci_typescript_docker_context", "test_reviewed_workflow_survives_real_docker_context"):
        "requires the separate owned scratch Docker context proof in quality",
}


def unexpected_skip(case: ET.Element) -> bool:
    skipped = case.find("skipped")
    if skipped is None:
        return False
    module = case.get("classname", "").removeprefix("tests.")
    reason = SEPARATE_PROOFS.get((module, case.get("name")))
    return not reason or skipped.get("type") != "pytest.skip" or skipped.get("message") != reason


def failed_source_lines(cases: list[ET.Element], file: str | None) -> str:
    """Only source line numbers leave CI, never JUnit attributes or payloads."""
    if not file:
        return ""
    module = Path(file).with_suffix("").as_posix().replace("/", ".")
    names = {
        case.get("name", "").partition("[")[0]
        for case in cases
        if (case.get("classname", "") == module or case.get("classname", "").startswith(module + "."))
        and (case.find("failure") is not None or case.find("error") is not None)
    }
    if not names:
        return ""
    try:
        source = subprocess.check_output(["git", "show", "HEAD:" + file], stderr=subprocess.DEVNULL)
        tree = ast.parse(source)
    except (OSError, subprocess.CalledProcessError, SyntaxError, ValueError):
        return ""
    lines = sorted({node.lineno for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name.startswith("test_") and node.name in names})
    return "; test definition lines: " + ", ".join(map(str, lines[:8])) if lines else ""


def verify_report(path: Path, *, file: str | None = None) -> int:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    if len(suites) != 1 or root.tag not in {"testsuite", "testsuites"}:
        raise ValueError("JUnit lacks its pytest suite")
    suite = suites[0]
    cases = suite.findall("testcase")
    # pytest counts passed subtests in the total but writes only one
    # testcase element for their enclosing test.
    reported = suite.get("tests", "")
    if not cases or not reported.isascii() or not reported.isdigit() or int(reported) < len(cases):
        raise ValueError("JUnit case population is incomplete")
    if (suite.get("errors") != "0" or suite.get("failures") != "0"
            or suite.get("skipped") != str(sum(case.find("skipped") is not None for case in cases))):
        raise ValueError("JUnit outcome totals are failed or inconsistent" + failed_source_lines(cases, file))
    module = Path(file).with_suffix("").as_posix().replace("/", ".") if file else None
    deferred = 0
    for case in cases:
        classname = case.get("classname", "")
        if not classname or not case.get("name"):
            raise ValueError("JUnit lacks a test identity")
        if module and not (classname == module or classname.startswith(module + ".")):
            raise ValueError("JUnit belongs to a different test file")
        if case.find("failure") is not None or case.find("error") is not None:
            raise ValueError("JUnit records a failed test")
        if case.find("skipped") is not None:
            if not file or unexpected_skip(case):
                raise ValueError("JUnit records an unreviewed skip")
            deferred += 1
    return deferred


def verify(shard: int) -> None:
    selected = Path(f"pytest-shard-{shard}.txt").read_text().splitlines()
    tracked = subprocess.check_output(
        ["git", "ls-tree", "-rz", "--name-only", "HEAD", "--", "tests"]
    ).decode().split("\0")
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= set(tracked):
        raise ValueError("test manifest is empty, duplicated or untracked")
    directory = Path(f"pytest-file-results-{shard}")
    deferred = 0
    failed_files = 0
    first_failure = None
    for index, filename in enumerate(selected, 1):
        digest = hashlib.sha256(filename.encode()).hexdigest()[:12]
        path = directory / f"{index:04d}-{digest}.xml"
        try:
            deferred += verify_report(path, file=filename)
        except (ET.ParseError, OSError, LookupError, ValueError) as exc:
            # Only fixed messages and the reviewed file identity leave the runner.
            category = str(exc) if type(exc) is ValueError else "missing or unreadable JUnit"
            failed_files += 1
            if first_failure is None:
                first_failure = f"{filename}: {category}"
            elif failed_files <= 15:
                print(f"{filename}: {category}", flush=True)
    if first_failure is not None:
        if failed_files > 1:
            print(f"Owned CI receipts failed for {failed_files} test files", flush=True)
        raise ValueError(first_failure)
    if len(list(directory.glob("*.xml"))) != len(selected):
        raise ValueError("shard has unmatched JUnit receipts")
    print(f"Owned shard verified {len(selected)} test files; {deferred} cases require separate proof")


QT_FOCUSED_TESTS = (
    "tests/test_qt_translation_fail_closed.py",
    "tests/test_qt_translation_scanner_applicability.py",
    "tests/test_node_scanner_applicability_inventory.py",
    "tests/test_scanner_applicability_v2.py",
    "tests/test_scanner_completion_gate.py",
    "tests/test_docker_scanner_install_auth.py",
)


def describe_owned_qt_failure() -> None:
    """Report reviewed source locations only; never publish JUnit values or payloads."""
    dirs: list[int] = []
    try:
        for name in ("audit-results", "qt-applicability"):
            dirs.append(os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=dirs[-1] if dirs else None))
        with os.fdopen(os.open("green.xml", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                               dir_fd=dirs[-1]), "rb") as report:
            if not stat.S_ISREG(os.fstat(report.fileno()).st_mode):
                raise ValueError("not a regular report")
            data = report.read(4_194_305)
        if len(data) > 4_194_304:
            raise ValueError("report exceeds limit")
        root = ET.fromstring(data)
        suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
        if len(suites) != 1 or root.tag not in {"testsuite", "testsuites"}:
            raise ValueError("invalid suite")
        cases = suites[0].findall("testcase")
        if not cases:
            raise ValueError("no cases")
    except (OSError, ET.ParseError, ValueError):
        print("Owned Qt failure: no usable focused receipt")
        return
    finally:
        for fd in reversed(dirs):
            os.close(fd)

    for file in QT_FOCUSED_TESTS:
        lines = failed_source_lines(cases, file)
        if lines:
            print(f"Owned Qt failure: {file}{lines}")

    for tag in ("failure", "error", "skipped"):
        print(f"Owned Qt {tag} cases: {sum(case.find(tag) is not None for case in cases)}")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--describe-owned-qt-failure":
            describe_owned_qt_failure()
        elif sys.argv[1] == "--require-all":
            verify_report(Path(sys.argv[2]))
        else:
            verify(int(sys.argv[1]))
    except (ET.ParseError, OSError, LookupError, UnicodeError):
        raise SystemExit("Owned CI receipt is missing or malformed") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
