"""Exercise the actual workflow shell and its private Semgrep capture boundary."""
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = "2" * 64


@pytest.fixture
def static_step(tmp_path):
    config = yaml.safe_load((ROOT / ".github/workflows/remediation-evidence.yml").read_bytes())
    steps = config["jobs"]["remediation-evidence"]["steps"]
    capture, static = [step for step in steps if step["name"] in {
        "Collect staged Semgrep before generating other reports", "Collect static evidence",
    }]
    assert capture["name"] == "Collect staged Semgrep before generating other reports"
    shell = "(\n" + capture["run"] + "\n)\n" + static["run"]
    checkout = tmp_path / "checkout"
    evidence = checkout / "remediation-evidence"
    binaries = tmp_path / "bin"
    temp = tmp_path / "runner-temp"
    for path in (evidence, checkout / "apps/web", binaries, temp):
        path.mkdir(parents=True)
    (checkout / "ordinary.py").write_text("value = 1\n")

    def command(name, source):
        exe = binaries / name
        exe.write_text(source)
        exe.chmod(0o755)

    command("bandit", '#!/bin/sh\nprintf \'{"results": []}\' > remediation-evidence/bandit.json\n')
    command("npm", "#!/bin/sh\nexit 0\n")
    command("semgrep", "#!/bin/sh\nexit 9\n")
    command("python", "#!" + sys.executable + "\n" + textwrap.dedent("""
        import os, pathlib, sys
        from argparse import ArgumentParser

        args = sys.argv[1:]
        assert args[0] == "-m"
        checkout = pathlib.Path.cwd()
        temp = pathlib.Path(os.environ["RUNNER_TEMP"])
        if args[1] == "scripts.collect_staged_semgrep":
            parser = ArgumentParser()
            for field in ("repo", "semgrep", "config", "output-dir"):
                parser.add_argument("--" + field, required=True)
            parsed = parser.parse_args(args[2:])
            assert pathlib.Path(parsed.repo).resolve() == checkout
            assert pathlib.Path(parsed.semgrep).name == "semgrep" and parsed.config == "auto"
            assert not (checkout / "remediation-evidence/osv.json").exists()
            assert not (checkout / "remediation-evidence/bandit.json").exists()
            assert os.environ["NICO_SEMGREP_CORE"] == str(temp / "core")
            captured = pathlib.Path(parsed.output_dir)
            assert captured.is_relative_to(temp) and not captured.is_relative_to(checkout)
            captured.mkdir()
            (captured / "test-private-capture").write_text("private scanner diagnostic")
            reasons = {
                "collector": "unrecognized-private-detail",
                "registry": "registry-rules-unavailable",
                "registry-access": "registry-http-403",
                "registry-rate-limit": "registry-http-429",
                "registry-upstream": "registry-http-503",
                "registry-redirect": "registry-redirect-rejected",
                "definition": "requested-rule-changed",
                "parse": "invalid-rule-config-root",
                "membership": "requested-rule-omitted-or-added",
                "advisory": "invalid-registry-pro-advisory",
                "timeout": "stage-rule-01234567-unfinished-32",
                "scan": "semgrep-scan-failed",
                "target": "semgrep-scan-target-parse",
                "rule": "semgrep-scan-rule-parse",
                "plan": "semgrep-plan-failed",
                "input": "snapshot-changed",
                "engine": "unexpected-semgrep-version",
            }
            if os.environ["FAULT"] in reasons:
                print("private scanner diagnostic", file=sys.stderr)
                print(f"Staged Semgrep collection failed ({reasons[os.environ['FAULT']]})", file=sys.stderr)
                sys.exit(2)
            print("2" * 64)
        elif args[1] == "scripts.verify_staged_semgrep":
            assert (pathlib.Path(args[2]) / "test-private-capture").is_file()
            if os.environ["FAULT"] == "verifier":
                sys.exit(1)
            print(("1" if os.environ["FAULT"] == "mismatch" else "2") * 64)
        else:
            raise AssertionError("unexpected workflow command")
    """))
    job_env = tmp_path / "job.env"
    job_env.touch()

    def run(fault=""):
        env = {"PATH": str(binaries) + ":/usr/bin:/bin", "RUNNER_TEMP": str(temp),
               "NICO_SEMGREP_CORE": str(temp / "core"), "GITHUB_ENV": str(job_env), "FAULT": fault}
        return subprocess.run(["/bin/bash", "-e", "-c", shell], cwd=checkout,
                              env=env, capture_output=True, text=True, timeout=10)

    return run, evidence, job_env


def test_capture_stays_outside_checkout_and_only_commitment_is_exported(static_step):
    run, evidence, job_env = static_step
    result = run()
    assert result.returncode == 0, result.stderr
    assert job_env.read_text().splitlines() == ["NICO_SEMGREP_CAPTURE_SHA256=" + ANCHOR]
    assert (evidence / "typescript.exit").read_text().strip() == "0"
    assert not list(evidence.glob("semgrep*"))
    assert "private scanner diagnostic" not in result.stdout + result.stderr


@pytest.mark.parametrize(("fault", "category"), [
    ("collector", "collector"), ("registry", "registry-fetch"), ("definition", "registry-plan-definition"),
    ("parse", "registry-parse"), ("membership", "registry-plan-membership"), ("advisory", "registry-pro-advisory"),
    ("registry-access", "registry-access"), ("registry-rate-limit", "registry-rate-limit"),
    ("registry-upstream", "registry-upstream"), ("registry-redirect", "registry-redirect"),
    ("timeout", "scanner-timeout"), ("scan", "scanner-exit"), ("plan", "scan-plan"),
    ("target", "scanner-target-parse"), ("rule", "scanner-config"),
    ("input", "input-identity"), ("engine", "scanner-identity"), ("verifier", "bundle-seal"),
    ("mismatch", "commitment-mismatch"),
])
def test_incomplete_or_unsealed_capture_cannot_claim_success(static_step, fault, category):
    run, evidence, job_env = static_step
    result = run(fault)
    assert result.returncode == 0  # Other analyzers still run; the receipt rejects this value.
    assert job_env.read_text().splitlines() == ["NICO_SEMGREP_CAPTURE_SHA256=incomplete"]
    assert (evidence / "typescript.exit").read_text().strip() == "0"
    assert "private scanner diagnostic" not in result.stdout + result.stderr
    assert not list(evidence.glob("semgrep*"))
    assert result.stdout == ""
    assert result.stderr == f"Staged Semgrep evidence collection failed ({category})\n"


@pytest.mark.parametrize("code", [0, 1])
def test_receipt_command_keeps_both_process_streams_private(tmp_path, code):
    config = yaml.safe_load((ROOT / ".github/workflows/remediation-evidence.yml").read_bytes())
    steps = config["jobs"]["remediation-evidence"]["steps"]
    body = next(s["run"] for s in steps if s["name"] == "Validate manifest schema and redaction boundary")
    inputs = tmp_path / "remediation-evidence"
    inputs.mkdir()
    for name in ("manifest.exit", "complexity.exit"):
        (inputs / name).write_text("0\n")
    exe = tmp_path / "python"
    # Only the receipt command produces private streams. The subsequent
    # successful digest recheck emits a distinct public summary.
    exe.write_text(f"""#!/bin/sh
if [ "$1" = "-" ]; then
    echo checked
    exit 0
fi
[ "$1" = "-m" ] && [ "$2" = "scripts.verify_remediation_receipt" ] || exit 3
echo private-output
echo private-warning >&2
exit {code}
""")
    exe.chmod(0o755)
    env = {"PATH": str(tmp_path) + ":/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path),
           "NICO_SEMGREP_CAPTURE_SHA256": ANCHOR}
    run = subprocess.run(["/bin/bash", "-e", "-c", body], cwd=tmp_path,
                         capture_output=True, text=True, env=env, timeout=10)
    assert run.returncode == code
    assert run.stdout == ("checked\n" if code == 0 else "")
    assert "private" not in run.stdout + run.stderr
    assert (tmp_path / "nico-remediation-receipt.stderr").read_text().strip() == "private-warning"
    assert (tmp_path / "nico-remediation-receipt.stdout").read_text().strip() == "private-output"
