"""Exercise Docker's real context filtering without pulls, RUN, or application build."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys

import pytest

from nico.nico_ci_typescript_github_v1 import TRUSTED_FILES, WORKFLOW

ROOT = Path(__file__).resolve().parents[1]
OWNED_PROOF = ROOT / "audit-results" / "owned-docker-context"
EXCLUDED = (".github/workflows/unrelated.yml", ".github/CODEOWNERS",
            ".github/actions/example/action.yml", ".github/workflows/nested/private.yml",
            ".git/config", ".env", "node_modules/example/index.js")


def stage_context(context):
    context.mkdir()
    shutil.copyfile(ROOT / ".dockerignore", context / ".dockerignore")
    for relative in TRUSTED_FILES:
        target = context / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    for relative in EXCLUDED:
        target = context / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("owned excluded sentinel")


def test_reviewed_workflow_survives_real_docker_context(tmp_path):
    # Same COPY . . context boundary as production, with no base image or RUN.
    assert "COPY . ." in (ROOT / "Dockerfile").read_text()
    if os.environ.get("NICO_OWNED_QUALIFICATION") == "true":
        if os.environ.get("NICO_OWNED_DOCKER_CONTEXT_CHECK") != "quality":
            pytest.skip("requires the separate owned scratch Docker context proof in quality")
        # The owned test process never calls Docker. The fixed host-side copy
        # exports this exact fixture between the isolated prepare/check steps.
        output = OWNED_PROOF / "export"
    else:
        context = tmp_path / "context"
        output = tmp_path / "export"
        stage_context(context)
        result = subprocess.run(
            ["docker", "build", "--network=none", "--pull=false", "--output",
             f"type=local,dest={output}", "-f", "-", str(context)],
            input="FROM scratch\nCOPY . /\n", text=True, capture_output=True,
            timeout=90, check=False,
            env={**os.environ, "DOCKER_CONFIG": str(tmp_path / "docker-config")},
        )
        assert result.returncode == 0, result.stdout + result.stderr
    for relative in TRUSTED_FILES:
        assert (output / relative).is_file(), f"reviewed controller file excluded: {relative}"
        assert hashlib.sha256((output / relative).read_bytes()).digest() == hashlib.sha256((ROOT / relative).read_bytes()).digest()
    for relative in EXCLUDED:
        assert not (output / relative).exists(), f"unrelated/private context included: {relative}"
    assert [p.relative_to(output).as_posix() for p in (output / ".github").rglob("*") if p.is_file()] == [WORKFLOW]


if __name__ == "__main__":
    if sys.argv[1:] != ["prepare-owned-ci-context"] or os.environ.get("NICO_OWNED_QUALIFICATION") != "true":
        raise SystemExit("Owned scratch Docker context preparation requires the explicit owned route")
    OWNED_PROOF.parent.mkdir(exist_ok=True)
    OWNED_PROOF.mkdir(mode=0o700)
    stage_context(OWNED_PROOF / "context")
    (OWNED_PROOF / "docker-config").mkdir(mode=0o700)
