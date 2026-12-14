"""Run the exact owned native contract files while keeping pytest payloads private."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


def run(files):
    expected = {Path(filename).stem for filename in files}
    with TemporaryDirectory(prefix="nico-owned-native-contracts-") as directory:
        report = Path(directory) / "contracts.xml"
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", f"--junitxml={report}", *files],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if not report.is_file():
            raise SystemExit("Owned native contract execution failed.")
        try:
            cases = list(ElementTree.parse(report).getroot().iter("testcase"))
        except ElementTree.ParseError:
            raise SystemExit("Owned native contract receipt is unreadable.") from None
    observed = set()
    for case in cases:
        module = case.get("classname", "").removeprefix("tests.").partition(".")[0]
        if module not in expected:
            raise SystemExit("Owned native contract module population is invalid.")
        observed.add(module)
        for tag in ("skipped", "failure", "error"):
            if case.find(tag) is not None:
                # Module names come from the checked-in workflow. Parameters, reasons
                # and captured output can contain payloads and never leave the runner.
                raise SystemExit(f"Owned native contract module {module} recorded {tag}.")
    if completed.returncode or not cases or observed != expected:
        raise SystemExit("Owned native contract execution is incomplete.")
    print(f"Verified {len(cases)} executed native contracts across {len(expected)} modules.")


if __name__ == "__main__":
    run(sys.argv[1:])
