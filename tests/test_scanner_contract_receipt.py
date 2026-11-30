from xml.etree import ElementTree as ET

import pytest

from scripts.scanner_contract_receipt import CORE_MODULES, LIVE_GITLAB, REAL_BINARIES, receipt


def report(tmp_path, cases, *, skipped=False):
    path = tmp_path / "report.xml"
    suite = ET.Element("testsuite", tests=str(len(cases)), errors="0", failures="0", skipped=str(int(skipped)))
    for module, name in cases:
        case = ET.SubElement(suite, "testcase", classname=module, name=name)
        ET.SubElement(case, "system-out").text = "never-retain-raw-output"
    if skipped:
        ET.SubElement(case, "skipped")
    ET.ElementTree(suite).write(path)
    return path


IDENTITY = dict(sha="1" * 40, tree="2" * 40, run="51", attempt="2")
SCANNER = "tests.test_scanner_live_contracts"
CORE = [(module, REAL_BINARIES if module == SCANNER else "test_contract") for module in sorted(CORE_MODULES)]


@pytest.mark.parametrize(("mode", "cases"), [("core", CORE), ("gitlab", [(SCANNER, LIVE_GITLAB)])])
def test_exact_passing_scanner_population_has_bounded_receipt(tmp_path, mode, cases):
    result = receipt(report(tmp_path, cases), mode, **IDENTITY)
    assert result["passed"] == len(cases) and result["sha"] == IDENTITY["sha"]
    assert "never-retain" not in str(result) and len(result["junit_sha256"]) == 64


@pytest.mark.parametrize(("mode","cases","skipped"), [
    ("core", CORE[:-1], False), ("gitlab", [(SCANNER, LIVE_GITLAB)], True),
    ("gitlab", [(SCANNER, REAL_BINARIES)], False), ("core", CORE + [(SCANNER, LIVE_GITLAB)], False),
])
def test_unexecuted_or_wrong_scanner_cases_cannot_receive_receipt(tmp_path, mode, cases, skipped):
    with pytest.raises(ValueError):
        receipt(report(tmp_path, cases, skipped=skipped), mode, **IDENTITY)
