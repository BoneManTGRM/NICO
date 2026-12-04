"""Regression tests for evidence retention and the bounded native CI schedule."""
from pathlib import Path
import json
import os
import subprocess
import sys

import yaml
import pytest

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_TEST_FILES = {
    'tests/test_cpp_fixture_tree.py', 'tests/test_cpp_bounded_fuzz.py',
    'tests/test_cpp_fuzz_tool_provisioning.py', 'tests/test_cpp_generated_context.py',
    'tests/test_cpp_combined_configuration.py', 'tests/test_cpp_compiler_evidence.py',
    'tests/test_assessment_cpp_full_project.py', 'tests/test_cpp_analysis_phase_boundary.py',
    'tests/test_cpp_native_test_binding.py', 'tests/test_assessment_worker_capacity_v1.py',
    'tests/test_cpp_fuzz_workspace.py', 'tests/test_cpp_native_test_timing.py',
    'tests/test_assessment_worker_archive.py',
}


def test_contract_tests_do_not_consume_the_native_job_execution_budget():
    workflow = yaml.safe_load((ROOT / '.github/workflows/cpp-full-project-integration.yml').read_text())
    assert workflow['permissions'] == {'contents': 'read'}
    jobs = workflow['jobs']
    regression = jobs['contract-regressions']
    native = jobs['owned-project-integration']
    assert native['needs'] == ['contract-regressions']
    assert native['timeout-minutes'] == 10
    assert all(jobs[name]['timeout-minutes'] == 5 for name in (
        'contract-regressions', 'exact-source', 'llvm-toolchain-inventory'))
    assert set(jobs) == {'contract-regressions', 'owned-project-integration', 'exact-source',
                         'llvm-toolchain-inventory', 'project-baseline-qualification'}
    assert jobs['project-baseline-qualification']['timeout-minutes'] == 155
    assert 'if' not in native and native.get('continue-on-error', False) is False
    assert 'services' not in regression
    commands = '\n'.join(step.get('run', '') for step in regression['steps'])
    for test in REQUIRED_TEST_FILES:
        assert test in commands
    assert ' -k ' not in commands and '|| true' not in commands
    native_commands = '\n'.join(step.get('run', '') for step in native['steps'])
    assert 'pytest' not in native_commands
    assert '--generated-headers --bounded-fuzz' in native_commands
    assert 'timeout 210s docker build --network=none' in native_commands
    assert 'services' in native and native['services']['postgres']
    assert not any(s.get('continue-on-error') for job in jobs.values() for s in job['steps'])


def test_ordinary_full_project_review_is_closed_before_external_acquisition_and_exports():
    workflow = yaml.safe_load((ROOT / ".github/workflows/cpp-full-project-integration.yml").read_bytes())
    guard = workflow["env"]["ORDINARY_REQUESTER_REVIEW"]
    assert "github.event.pull_request.head.repo.full_name == github.repository" in guard
    assert "github.head_ref == 'fix/ordinary-direct-return-privacy'" in guard and "github.base_ref == 'main'" in guard
    assert "github.ref == 'refs/heads/fix/ordinary-direct-return-privacy'" in guard
    jobs = workflow["jobs"]
    decision = jobs["owned-project-integration"]["steps"][0]
    assert decision["if"] == "env.ORDINARY_REQUESTER_REVIEW == 'true'" and "exit 1" in decision["run"]
    assert not decision.get("continue-on-error") and not jobs["owned-project-integration"].get("continue-on-error")
    assert jobs["project-baseline-qualification"]["needs"] == ["owned-project-integration"]
    assert jobs["project-baseline-qualification"]["if"] == (
        "${{ !(github.event_name == 'workflow_dispatch' && "
        "(github.ref == 'refs/heads/qualification/owned-requester-evidence' || "
        "github.ref == 'refs/heads/qualification/owned-worker-boundary')) }}"
    )
    for job in jobs.values():
        for step in job["steps"]:
            if "git archive" in step.get("run", ""):
                assert "env.ORDINARY_REQUESTER_REVIEW != 'true'" in step["if"]
            if step.get("uses", "").startswith("actions/upload-artifact@"):
                if step["with"]["path"] == "llvm-inventory-verified.json":
                    assert job is jobs["llvm-toolchain-inventory"] and step["if"] == "success()"
                    assert "--bounded-receipt llvm-inventory-verified.json" in job["steps"][-2]["run"]
                else:
                    assert "env.ORDINARY_REQUESTER_REVIEW != 'true'" in step["if"]


def test_hard_interruption_retains_unproven_attempt_and_never_implies_execution(tmp_path):
    output = tmp_path / 'interrupted-control'
    # Abrupt exit models a CI cancellation where finally/atexit cannot run.
    # Stop before consume_control can acquire a job or launch any target code.
    program = """
import os, sys
from scripts import qualify_cpp_full_project_integration as control
control.consume_control = lambda *args, **kwargs: os._exit(71)
sys.argv = ['owned-control', '--image', 'sha256:' + 'd' * 64,
            '--generated-headers', '--bounded-fuzz', '--output', sys.argv[1]]
control.main()
"""
    result = subprocess.run([sys.executable, '-c', program, str(output)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False)
    assert result.returncode == 71, result.stderr.decode(errors='replace')
    evidence = json.loads((output / 'receipt.json').read_bytes())
    assert evidence['status'] == 'UNPROVEN'
    assert evidence['stage'] == 'control_requested'
    assert evidence['active_control_negative'] is False
    assert evidence['controls'] == [] and evidence['reports'] == []
    assert evidence['synthetic_issuer'] is True
    assert evidence['production_qualified'] is False and evidence['bitcoin_executed'] is False
    assert not list(output.glob('*.tmp'))


def test_native_result_is_retained_before_persistence_lookup_can_be_interrupted(tmp_path):
    output = tmp_path / 'returned-control'
    program = """
import os, sys
from scripts import qualify_cpp_full_project_integration as control
from nico import scanner_worker
control.consume_control = lambda *args, **kwargs: {
    'receipt': {'synthetic_retention_test': True},
    'canonical_record': {'scan_id': 'synthetic-scan'}}
scanner_worker.get_scan = lambda *args, **kwargs: os._exit(72)
sys.argv = ['owned-control', '--image', 'sha256:' + 'd' * 64,
            '--generated-headers', '--bounded-fuzz', '--output', sys.argv[1]]
control.main()
"""
    result = subprocess.run([sys.executable, '-c', program, str(output)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False)
    assert result.returncode == 72, result.stderr.decode(errors='replace')
    evidence = json.loads((output / 'receipt.json').read_bytes())
    assert evidence['stage'] == 'native_receipt_returned'
    assert evidence['status'] == 'UNPROVEN'
    assert evidence['controls'][0]['receipt'] == {'synthetic_retention_test': True}
    assert 'persisted_record' not in evidence['controls'][0]
    assert evidence['reports'] == [] and evidence['production_qualified'] is False


@pytest.mark.parametrize("filename", [
    "cpp-full-project-integration.yml", "native-timeout-diagnostic.yml",
])
def test_pending_native_workflows_are_queued_without_replacing_each_other(filename):
    # cancel-in-progress=false protects a running job, NOT the default pending slot.
    # Both participants must opt into GitHub's FIFO queue to preserve diagnostics.
    workflow = yaml.safe_load((ROOT / ".github/workflows" / filename).read_text())
    concurrency = workflow["concurrency"]
    assert concurrency.get("queue") == "max", "pending native evidence can be cancelled"
    assert concurrency["cancel-in-progress"] is False
    assert concurrency["group"] == "cpp-full-project-integration-${{ github.ref }}"


def test_native_queue_remains_serial_and_preserves_existing_execution_boundaries():
    directory = ROOT / ".github/workflows"
    full = yaml.safe_load((directory / "cpp-full-project-integration.yml").read_text())
    diagnostic = yaml.safe_load((directory / "native-timeout-diagnostic.yml").read_text())
    assert full["concurrency"] == diagnostic["concurrency"]
    assert full["permissions"] == {"contents": "read"}
    assert diagnostic["permissions"] == {"contents": "read", "actions": "read"}
    assert full["jobs"]["project-baseline-qualification"]["timeout-minutes"] == 155
    isolated = diagnostic["jobs"]["isolated-diagnostic"]
    assert isolated["timeout-minutes"] == 55
    assert "head.repo.full_name == github.repository" in isolated["if"]
    guard = next(step for step in isolated["steps"] if step.get("id") == "need")
    assert 'test "$status" = completed' in guard["run"]
    assert "success) echo 'required=false'" in guard["run"]
    assert "failure) echo 'required=true'" in guard["run"]


def test_owned_requester_dispatch_restricts_execution_to_existing_owned_jobs():
    workflow = yaml.safe_load((ROOT / '.github/workflows/cpp-full-project-integration.yml').read_text())
    jobs = workflow['jobs']
    ref = "refs/heads/qualification/owned-requester-evidence"
    boundary = "refs/heads/qualification/owned-worker-boundary"
    owned = f"github.event_name == 'workflow_dispatch' && (github.ref == '{ref}' || github.ref == '{boundary}')"
    normal = "${{ !(" + owned + ") }}"
    assert set(workflow[True]) == {'pull_request', 'workflow_dispatch'}
    for name in ('exact-source', 'project-baseline-qualification', 'llvm-toolchain-inventory'):
        assert jobs[name]['if'] == normal
    native = jobs['owned-project-integration']
    assert native['env']['OWNED_REQUESTER_ONLY'] == '${{ ' + owned + ' }}'
    fixture, issued = [step for step in native['steps'] if 'qualify_owned_requester_native' in step.get('run', '')]
    assert issued['if'] == fixture['if'] and issued['env']['OWNED_FIXTURE'] == fixture['env']['OWNED_FIXTURE']
    assert native['steps'].index(issued) == native['steps'].index(fixture) + 1
    assert fixture['if'] == "env.OWNED_REQUESTER_ONLY == 'true'"
    choices = workflow[True]['workflow_dispatch']['inputs']['owned_fixture']
    assert choices['type'] == 'choice' and choices['default'] == 'cpp-only'
    assert choices['options'] == ['cpp-only', 'c-only', 'mixed']
    assert fixture['env'] == {'OWNED_FIXTURE': "${{ inputs.owned_fixture || 'cpp-only' }}",
                              'OWNED_POSTGRES_ID': '${{ job.services.postgres.id }}'}
    postgres = native['services']['postgres']
    assert postgres['ports'] == ["${{ " + owned + " && '127.0.0.1:5432:5432' || '5432:5432' }}"]
    assert "${{ " + owned + " && '--log-driver=none' || '' }}" in postgres['options']
    assert fixture['run'].splitlines() == [
        'set -eu',
        'test "$(docker inspect --format \'{{.HostConfig.LogConfig.Type}}\' "$OWNED_POSTGRES_ID")" = none',
        'test "$(docker port "$OWNED_POSTGRES_ID" 5432/tcp)" = 127.0.0.1:5432',
        'case "$OWNED_FIXTURE" in cpp-only|c-only|mixed) ;; *) exit 2 ;; esac',
        'python -m scripts.qualify_owned_requester_native --workflow-receipt missing "$OWNED_FIXTURE" 3>"$RUNNER_TEMP/nico-owned-missing.json" >/dev/null 2>&1']
    assert issued['run'].splitlines() == ['set -eu',
        'if ! python -m scripts.qualify_owned_requester_native --workflow-receipt published "$OWNED_FIXTURE" 3>"$RUNNER_TEMP/nico-owned-published.json" >/dev/null 2>&1; then',
        '  marker=""',
        '  if ! marker="$(python -m scripts.qualify_owned_requester_native --workflow-failure-marker "$RUNNER_TEMP/nico-owned-published.json" 3>&1 >/dev/null 2>&1)"; then',
        '    marker=""',
        '  fi',
        '  printf \'%s\\n\' "${marker:-Owned native qualification failed: details unavailable}"',
        '  exit 1', 'fi']
    setup = native['steps'][:native['steps'].index(fixture)]
    restricted = "env.OWNED_REQUESTER_ONLY != 'true' && env.OWNED_NATIVE_REVIEW != 'true'"
    assert all(step.get('if') == restricted for step in setup
               if 'docker build' in step.get('run', '') or step.get('with', {}).get('repository'))
    assert all('upload-artifact' not in s.get('uses', '') and
               s.get('with', {}).get('repository') in (None, 'cppcheck-opensource/cppcheck') for s in setup)
    after_fixture = native['steps'][native['steps'].index(issued) + 1:]
    producer, header, pdfs = after_fixture[:3]
    assert producer['id'] == 'retained' and '--export-job-metadata' in producer['run']
    assert header['name'] == 'Verified owned native receipt ${{ steps.retained.outputs.header }}'
    assert pdfs['name'] == 'Verified private PDF hashes ${{ steps.retained.outputs.pdfs }}'
    assert all(step["if"] == "env.OWNED_REQUESTER_ONLY == 'true'" for step in [producer, header, pdfs])
    for step in after_fixture[3:]:
        if step.get('uses', '').startswith('actions/upload-artifact@'):
            assert step['if'] == "always() && " + restricted + " && env.ORDINARY_REQUESTER_REVIEW != 'true'"
        else:
            assert step['if'] == restricted
    commands = [s for s in jobs['contract-regressions']['steps'] if 'run' in s]
    assert {s['if'] for s in commands} == {normal, owned, "env.OWNED_NATIVE_REVIEW == 'true'"}
    preflight = next(s for s in commands if s.get("name") == "Bind owned qualification to NICO before tool setup")
    assert preflight["if"] == owned
    assert 'test "$GITHUB_REPOSITORY" = BoneManTGRM/NICO' in preflight["run"]
    assert 'test "$GITHUB_RUN_ATTEMPT" = 1' in preflight["run"]
    assert 'test "$EXPECTED_SHA" = "$GITHUB_SHA"' in preflight["run"]
    assert 'test "$EXPECTED_TREE" = "$(git rev-parse' in preflight["run"]



@pytest.mark.parametrize("body,expected_success", [
    ("pass", True),
    ("import pytest; pytest.skip('private-test-payload')", False),
    ("raise ValueError('private-test-payload')", False),
    ("print('private-test-payload'); pass", True),
])
def test_owned_native_contract_gate_requires_execution_and_keeps_output_private(tmp_path, body, expected_success):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_private_contract.py").write_text(f"def test_example():\n    {body}\n")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify_owned_native_contracts.py"), "tests/test_private_contract.py"],
        cwd=tmp_path, capture_output=True, timeout=30, check=False,
    )
    assert (result.returncode == 0) == expected_success
    assert b"private-test-payload" not in result.stdout + result.stderr


def test_owned_native_contract_gate_rejects_an_empty_selected_module(tmp_path):
    (tmp_path / "test_executed.py").write_text("def test_present(): pass\n")
    (tmp_path / "test_empty.py").write_text("")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify_owned_native_contracts.py"), "test_executed.py", "test_empty.py"],
        cwd=tmp_path, capture_output=True, timeout=30, check=False,
    )
    assert result.returncode and b"incomplete" in result.stderr
