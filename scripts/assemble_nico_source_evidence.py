"""Combine two fresh, non-scoring NICO-owned exact-source observations.

Read a pinned local object store only, with no workflow, assessment, target
code, or tests executed. Output is intentionally not bound to a live run.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

_REVISION = "3651e708d577bd935381ecfa955af41b23ce75df"
_TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"
_REPO = "BoneManTGRM/NICO"
_TOOL_PINS = {'assemble_cli_facade_evidence.py': 'dd56d77d1f7d4910ceb07f426c523d52e14174100b55259891a5afab27a2f6a7', 'replay_nico_ci_capacity_config.py': '20adb629a45348d205567ae3d90a12724dbe6041752c4543d1657080c7a7c6b2'}


def _canonical(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _run_tool(name):
    directory = Path(__file__).resolve().parent
    path = directory / name
    if path.resolve() != path or _digest(path.read_bytes()) != _TOOL_PINS[name]:
        raise ValueError("unverified source reviewer")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    r = subprocess.run([sys.executable, "-I", str(path)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                       timeout=45, check=True)
    if not 0 < len(r.stdout) <= 16 * 1024:
        raise ValueError("unverified source evidence")
    obj = json.loads(r.stdout)
    if (type(obj) is not dict or (obj.get("repository"), obj.get("revision"), obj.get("tree"))
            != (_REPO, _REVISION, _TREE) or obj.get("status") != "source_match"
            or obj.get("score_effect") != "none"):
        raise ValueError("evidence scope mismatch")
    return obj


def _assemble():
    cli = _run_tool("assemble_cli_facade_evidence.py")
    ci = _run_tool("replay_nico_ci_capacity_config.py")
    if (cli.get("version") != "nico.cli-facade-import-admission.v1"
            or ci.get("version") != "nico.source-ci-capacity-configuration.v1"
            or type(cli.get("observations")) is not list or len(cli["observations"]) != 8
            or type(ci.get("configured_shards")) is not int or ci["configured_shards"] != 12):
        raise ValueError("unsupported source fact")
    out = {
        "version": "nico.source-review-two-facts.v1", "status": "source_match",
        "scope": {"repository": _REPO, "commit_sha": _REVISION, "tree_sha": _TREE},
        "assessment_binding": None, "score_effect": "none",
        "facts": [
            {"id": "cli_explicit_imports", "observation_count": 8, "digest": _digest(_canonical(cli))},
            {"id": "ci_configured_shards", "observation_count": 12, "digest": _digest(_canonical(ci))},
        ],
        "limitations": ["no_live_assessment", "no_workflow_execution", "no_architecture_grade"],
    }
    return {**out, "manifest_sha256": _digest(_canonical(out))}


def main():
    try:
        result = _assemble()
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        print(json.dumps({"status": "unknown", "assessment_binding": None, "score_effect": "none"}))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
