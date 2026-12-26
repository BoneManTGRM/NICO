import hashlib
import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree as ET

import pytest

from scripts import verify_owned_ci_skips as receipts


ROOT = Path(__file__).resolve().parents[1]
MODULE = "tests.test_owned_ci_receipts"
FILENAME = "tests/test_owned_ci_receipts.py"


def write_result(path, classname=MODULE, name="test_synthetic", result=None):
    suite = ET.Element("testsuite", tests="1" if classname else "0", errors="0", failures="0",
                       skipped="1" if result and result[0] == "skipped" else "0")
    if classname:
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if result:
            tag, reason = result
            ET.SubElement(case, tag, message=reason, type="pytest.skip" if tag == "skipped" else tag)
    ET.ElementTree(suite).write(path)


@pytest.mark.parametrize(("classname", "result"), [
    (None, None),
    ("tests.test_unrelated", None),
    (MODULE, ("failure", "private-assertion")),
    (MODULE, ("error", "private-traceback")),
    (MODULE, ("skipped", "private-reason")),
])
def test_shard_refuses_incomplete_or_wrong_file_results(tmp_path, classname, result):
    path = tmp_path / "result.xml"
    write_result(path, classname=classname, result=result)
    with pytest.raises(ValueError) as exc:
        receipts.verify_report(path, file=FILENAME)
    assert "private" not in str(exc.value)


def test_general_shard_defers_only_the_exact_separate_proof(tmp_path):
    path = tmp_path / "result.xml"
    (module, name), reason = next(iter(receipts.SEPARATE_PROOFS.items()))
    file = f"tests/{module}.py"
    write_result(path, "tests." + module, name, ("skipped", reason))
    assert receipts.verify_report(path, file=file) == 1
    with pytest.raises(ValueError):
        receipts.verify_report(path)
    write_result(path, "tests." + module, name, ("skipped", "different"))
    with pytest.raises(ValueError):
        receipts.verify_report(path, file=file)


def test_shard_binds_each_xml_to_the_ordered_tracked_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(receipts.subprocess, "check_output", lambda argv: FILENAME.encode() + b"\0")
    Path("pytest-shard-0.txt").write_text(FILENAME + "\n")
    directory = Path("pytest-file-results-0")
    directory.mkdir()
    wrong = directory / "unrelated.xml"
    write_result(wrong)
    with pytest.raises(ValueError, match="missing or unreadable"):
        receipts.verify(0)
    digest = hashlib.sha256(FILENAME.encode()).hexdigest()[:12]
    wrong.rename(directory / f"0001-{digest}.xml")
    receipts.verify(0)


def test_inherited_offline_marker_cannot_run_owned_step_if_isolation_fails(tmp_path):
    script = tmp_path / "step.sh"
    script.write_text('echo private-output; echo executed > "$HOME/ran"\n')
    (tmp_path / "_runner_file_commands").mkdir()
    # The negative control never changes namespaces or invokes real sudo.
    sudo = tmp_path / "sudo"
    sudo.write_text("#!/bin/sh\nexit 37\n")
    sudo.chmod(0o755)
    env = {"NICO_OWNED_QUALIFICATION": "true", "NICO_CI_OFFLINE": "1",
           "HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.defpath}",
           "RUNNER_TEMP": str(tmp_path), "GITHUB_ENV": str(tmp_path / "_runner_file_commands/env")}
    command = ["bash", str(ROOT / "scripts/run_owned_ci_offline.sh"), str(script)]
    owned = subprocess.run(command, env=env, capture_output=True)
    assert owned.returncode != 0 and owned.stdout == owned.stderr == b""
    assert not (tmp_path / "ran").exists()
    ordinary = subprocess.run(command, env={**env, "NICO_OWNED_QUALIFICATION": "false"}, capture_output=True)
    assert ordinary.returncode == 0 and (tmp_path / "ran").exists()


def test_qualification_isolation_cannot_be_skipped_by_the_step_environment():
    workflow = (ROOT / ".github/workflows/nico-ci.yml").read_text()
    assert "NICO_CI_OFFLINE" not in workflow
    for step in ("Prove the fail-closed applicability boundaries",
                 "Run focused fail-closed regressions on the corrected source",
                 "Verify the fixed NICO-owned Qt corpus", "Run file integrity regression test",
                 "Run isolated test files"):
        body = workflow.split("    - name: " + step + "\n", 1)[1].split("    - name:", 1)[0]
        assert "shell: bash scripts/run_owned_ci_offline.sh {0}" in body


def test_owned_docker_context_uses_fixed_export_and_mandatory_isolated_verification():
    import yaml
    jobs = yaml.safe_load((ROOT / ".github/workflows/nico-ci.yml").read_bytes())["jobs"]
    quality = jobs["quality"]["steps"]
    index = next(i for i, step in enumerate(quality) if step.get("name") == "Stage the owned scratch Docker context")
    stage, export, verify = quality[index:index + 3]
    for step in (stage, export, verify):
        assert step["if"] == "env.NICO_OWNED_QUALIFICATION == 'true'"
        assert not step.get("continue-on-error")
    for step in (stage, verify):
        assert step["shell"] == "bash scripts/run_owned_ci_offline.sh {0}"
        assert "tests/test_nico_ci_typescript_docker_context.py" in step["run"]
    assert export["shell"] == "bash"
    assert "env" not in export and "actions/upload-artifact" not in export.get("uses", "")
    assert "env -i" in export["run"] and "docker build --network=none --pull=false" in export["run"]
    assert export["run"].split("<<'DOCKERFILE'\n", 1)[1] == "FROM scratch\nCOPY . /\nDOCKERFILE\n"
    assert "--require-all audit-results/owned-docker-context/result.xml" in verify["run"]
    assert "quality" in jobs["test"]["needs"]
    assert 'test "$QUALITY_RESULT" = "success"' in jobs["test"]["steps"][0]["run"]


def test_workflow_consumes_positive_scope_before_external_corpus_and_public_uploads():
    import yaml
    jobs = yaml.safe_load((ROOT / ".github/workflows/nico-ci.yml").read_bytes())["jobs"]
    qt = jobs["qt_applicability"]
    route = qt["steps"][1]
    assert route["id"] == "route" and "set -euo pipefail" in route["run"]
    assert "python3 scripts/requester_ci_scope.py" in route["run"]
    assert "true|false" in route["run"] and "$GITHUB_OUTPUT" in route["run"] and "$GITHUB_ENV" in route["run"]
    assert "continue-on-error" not in route
    assert "python3 scripts/ordinary_publisher_first_push.py" in route["run"]
    assert 'test "$owned" = false' in route["run"]
    assert qt["outputs"] == {
        "owned": "${{ steps.route.outputs.owned }}",
        "publisher_tree": "${{ steps.route.outputs.publisher_tree }}",
    }
    assert qt["steps"][0]["with"]["fetch-depth"] == "${{ github.event_name == 'push' && (github.ref == 'refs/heads/main' || github.ref == 'refs/heads/release/ordinary-publisher-1953-e9c35214-v2') && '0' || '1' }}"
    external = next(step for step in qt["steps"] if step.get("with", {}).get("repository") == "bitcoin/bitcoin")
    local = next(step for step in qt["steps"] if "verify_owned_qt_translation_corpus.py" in step.get("run", ""))
    assert external["if"] == (
        "env.NICO_OWNED_QUALIFICATION == 'false' && env.NICO_ORDINARY_PUBLISHER_QT == 'false'"
    )
    original = next(step for step in qt["steps"] if "verify_qt_translation_corpus.py" in step.get("run", ""))
    assert original["if"] == external["if"]
    assert local["if"] == (
        "env.NICO_OWNED_QUALIFICATION == 'true' || env.NICO_ORDINARY_PUBLISHER_QT == 'true'"
    )
    for name in ("quality", "test_shards"):
        assert jobs[name]["needs"] == "qt_applicability"
        assert jobs[name]["env"]["NICO_OWNED_QUALIFICATION"] == "${{ needs.qt_applicability.outputs.owned }}"
        checkout, guard = jobs[name]["steps"][:2]
        assert checkout["with"]["persist-credentials"] == (
            "${{ env.NICO_OWNED_QUALIFICATION == 'false' && needs.qt_applicability.outputs.publisher_tree == '' }}"
        )
        assert guard["if"] == "needs.qt_applicability.outputs.publisher_tree != ''"
        assert guard["env"]["EXPECTED_PUBLISHER_TREE"] == "${{ needs.qt_applicability.outputs.publisher_tree }}"
        assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in guard["run"]
        assert "continue-on-error" not in guard
    for job in jobs.values():
        for step in job["steps"]:
            if "actions/upload-artifact@" in step.get("uses", ""):
                assert step["if"] == "always() && env.NICO_OWNED_QUALIFICATION == 'false'"


@pytest.mark.parametrize("branch", ["release/ordinary-self-serve", "qualification/owned-requester-evidence", "unrelated"])
def test_repo_branch_and_pr_routes(branch):
    from scripts.requester_ci_scope import REPOSITORY, owned_ci_route
    head = "a" * 40
    branch_ref = "refs/heads/" + branch
    expected = branch != "unrelated"
    push = {"ref": branch_ref, "after": head}
    assert owned_ci_route("push", push, REPOSITORY, branch_ref, head) is expected
    with pytest.raises(ValueError):
        owned_ci_route("push", push, REPOSITORY, "refs/heads/main", head)
    pr = {"pull_request": {"head": {"sha": head, "ref": branch, "repo": {"full_name": REPOSITORY}},
                           "base": {"ref": "main", "repo": {"full_name": REPOSITORY}}}}
    assert owned_ci_route("pull_request", pr, REPOSITORY, "refs/pull/1/merge", head) is expected
    with pytest.raises(ValueError):
        owned_ci_route("pull_request", pr, REPOSITORY, "refs/pull/1/merge", "b" * 40)
    pr["pull_request"]["base"]["ref"] = "other"
    assert not owned_ci_route("pull_request", pr, REPOSITORY, "refs/pull/1/merge", head)
    pr["pull_request"]["base"]["ref"] = "main"
    pr["pull_request"]["head"]["repo"]["full_name"] = "fork/NICO"
    assert not owned_ci_route("pull_request", pr, REPOSITORY, "refs/pull/1/merge", head)
    assert not owned_ci_route("workflow_dispatch", {}, REPOSITORY, branch_ref, head)


@pytest.mark.parametrize("path,expected", [
    ("docs/unrelated.md", "false"), ("nico/self_serve_candidate/requester_reports.py", "true"),
    ("nico/native_automated_issuance.py", "true"),
])
def test_exact_post_squash_main_range_and_unverifiable_event(tmp_path, path, expected):
    import json
    from scripts.requester_ci_scope import MAIN_REF, REPOSITORY
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid",
                                        *args], cwd=tmp_path, text=True).strip()
    git("init", "-q")
    git("commit", "--allow-empty", "-qm", "base")
    before = git("rev-parse", "HEAD")
    file = tmp_path / path
    file.parent.mkdir(parents=True)
    file.write_text("owned test")
    git("add", ".")
    git("commit", "-qm", "squashed change")
    after = git("rev-parse", "HEAD")
    event = {"ref": MAIN_REF, "before": before, "after": after, "forced": False}
    event_path = tmp_path / "push.json"
    env = {**os.environ, "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REF": MAIN_REF,
           "GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_PATH": str(event_path)}
    for override in ({}, {"before": None}, {"before": "0" * 40}, {"before": "a" * 40},
                     {"before": after}, {"forced": True}, {"after": before}, {"ref": "refs/heads/wrong"}):
        event_path.write_text(json.dumps({**event, **override}))
        result = subprocess.run([os.sys.executable, str(ROOT / "scripts/requester_ci_scope.py")],
                                cwd=tmp_path, env=env, capture_output=True, text=True)
        if override:
            assert result.returncode != 0 and result.stdout == ""
        else:
            assert result.returncode == 0 and result.stdout.strip() == expected



def test_staged_semgrep_is_provisioned_on_its_actual_shards_before_isolation():
    import yaml
    from scripts.nico_ci_shards import assign_shards, needs_semgrep

    jobs = yaml.safe_load((ROOT / ".github/workflows/nico-ci.yml").read_bytes())["jobs"]
    shards = jobs["test_shards"]
    steps = shards["steps"]
    index = next(i for i, step in enumerate(steps) if step.get("name") == "Run isolated test files")
    provision, execute = steps[index - 1:index + 1]
    assert provision["name"] == "Provision pinned Semgrep for selected test files"
    assert provision["env"]["NICO_TEST_SHARDS"] == execute["env"]["NICO_TEST_SHARDS"]
    assert "assign_shards(" in provision["run"] and "assign_shards(" in execute["run"]
    assert "semgrep==1.185.0" in provision["run"] and "GITHUB_PATH" in provision["run"]
    assert 'ln -s "$venv/bin/semgrep" "$tool_bin/semgrep"' in provision["run"]
    assert '"$tool_bin" >>' in provision["run"]
    assert execute["shell"] == "bash scripts/run_owned_ci_offline.sh {0}"
    paths = [p.relative_to(ROOT) for p in (ROOT / "tests").rglob("test_*.py")]
    from pathlib import Path
    buckets, _ = assign_shards(paths, len(shards["strategy"]["matrix"]["shard"]))
    enabled = [p for bucket in buckets if needs_semgrep(bucket) for p in bucket]
    assert Path("tests/test_staged_semgrep_rules.py") in enabled
    assert Path("tests/test_staged_semgrep_workflow.py") in enabled
    assert any(not needs_semgrep(bucket) for bucket in buckets)


def test_ordinary_publisher_bootstrap_has_no_publication_or_environment():
    import yaml

    path = ROOT / ".github/workflows/ordinary-ci-publisher.yml"
    workflow = yaml.load(path.read_bytes(), Loader=yaml.BaseLoader)
    assert set(workflow) == {"name", "on", "permissions", "jobs"}
    assert workflow["on"] == {"push": {"branches": ["release/ordinary-publisher-1953-e9c35214-v2"]}}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"bootstrap-review"}
    job = workflow["jobs"]["bootstrap-review"]
    assert set(job) == {"if", "runs-on", "timeout-minutes", "steps"}
    assert job["if"] == "github.repository == 'BoneManTGRM/NICO' && github.run_attempt == 1"
    checkout, source = job["steps"]
    assert checkout["uses"] == "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
    assert checkout["with"] == {
        "ref": "${{ github.sha }}", "fetch-depth": "2", "persist-credentials": "false",
    }
    assert set(source) == {"name", "shell", "run"}
    assert 'test "$(git rev-parse HEAD^)" = 54b52c457ae8ef00d69655d8da9bb86b31c5792f' in source["run"]
    assert "ordinary_publisher_first_push.py" in source["run"]
    assert "ast.parse" in source["run"]


def test_publisher_readback_accepts_admit_and_rejects_stale_relock(monkeypatch):
    import io
    import zipfile
    import yaml
    from scripts import ordinary_receipt_1948 as receipt

    workflow = yaml.load((ROOT / receipt.PATH).read_bytes(), Loader=yaml.BaseLoader)
    assert list(workflow["jobs"]) == ["admit", "readiness", "record", "readback"]
    args = ("a" * 40, "b" * 40, 101, 102, {"scope": "test"}, {})
    sha, _, run, *_ = args
    success = dict(status="completed", conclusion="success")
    jobs = [dict(id=i, name=name, run_id=run, run_attempt=1, head_sha=sha, **success)
            for i, name in enumerate(workflow["jobs"], 1)]
    jobs[-1].update(status="in_progress", conclusion=None)
    upload = workflow["jobs"]["record"]["steps"][-1]
    jobs[2]["steps"] = [dict(number=4, name=upload["name"], **success)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("mirror-verdict.json", receipt.payload(*args))
    data = buf.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    name = upload["with"]["name"]
    source = dict(id=run, head_sha=sha, head_branch=receipt.route.BRANCH,
                  repository_id=receipt.route.REPO_ID, head_repository_id=receipt.route.REPO_ID)
    row = dict(id=103, name=name, expired=False, workflow_run=source,
               size_in_bytes=len(data), digest="sha256:" + digest)
    pages = {
        "/actions/runs/101/attempts/1/jobs": dict(total_count=4, jobs=jobs),
        "/actions/runs/101/artifacts": dict(total_count=1, artifacts=[row]),
    }
    lines = [
        "##[group]Run " + upload["uses"], "with:", "  name: " + name, "##[endgroup]",
        "SHA256 digest of uploaded artifact is " + digest,
        f"Artifact {name} successfully finalized. Artifact ID 103",
        f"Artifact {name} has been successfully uploaded! Final size is {len(data)} bytes. Artifact ID is 103",
        "Artifact download URL: https://github.com/BoneManTGRM/NICO/actions/runs/101/artifacts/103",
    ]
    log = "".join(f"2026-12-26T00:00:00.1Z {line}\n" for line in lines).encode()
    downloads = {"/actions/jobs/3/steps/4/logs": log, "/actions/artifacts/103/zip": data}
    monkeypatch.setattr(receipt.reader, "_download", lambda op, token, path, limit: downloads[path])

    def read():
        return receipt.readback(lambda path, **kw: pages[path], None, None, *args)

    assert read() == (103, row["digest"])
    jobs[0]["name"] = "relock"
    with pytest.raises(receipt.reader.ReadbackDenied, match="receipt-binding"):
        read()
