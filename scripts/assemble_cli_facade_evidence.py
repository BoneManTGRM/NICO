"""Assemble exact, narrow NICO-owned Architecture evidence with two readers.

Run the trusted tool bundle with python -I from an existing NICO Git object
store. Uses no checkout, application import, assessment, or score decision.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

_ROOT = Path(__file__).resolve().parents[1]
_PINS = {'scripts/replay_cli_facade_imports.py': '0cde1c5c10f55a5326532a64de8d203166a2d5dbfb9b3c2bc8663f0e8dd83bc9', 'scripts/replay_cli_facade_tokens.py': '913e2f82a1dbd6ef2d177b38d198608793536ce8dcc51b32eca0c01fb0dc61c9', 'nico/cli_facade_admission_v1.py': '6d3f28f702951f3b8e332cbb49cd63c01b07bc4f5fe1899cbcff543d577a91e6'}
_MAX_WITNESS_BYTES = 16 * 1024


def _trusted_bundle():
    for relative, digest in _PINS.items():
        p = _ROOT / relative
        if p.resolve() != p or not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("internal reviewer bundle mismatch")


def _replay(script):
    # Restrict Git to existing local objects. Avoid inherited repository/override
    # env vars and allow neither prompts nor remote lazy object fetches.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run([sys.executable, "-I", str(_ROOT / script)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, check=True, timeout=30)
    if not 0 < len(result.stdout) <= _MAX_WITNESS_BYTES:
        raise ValueError("reviewer output unavailable")
    return json.loads(result.stdout)


def main():
    try:
        _trusted_bundle()
        first = _replay("scripts/replay_cli_facade_imports.py")
        second = _replay("scripts/replay_cli_facade_tokens.py")
        admit = runpy.run_path(str(_ROOT / "nico/cli_facade_admission_v1.py"))["admit_cli_facade_imports"]
        proof = admit(ast_replay=first, token_replay=second)
        if proof.get("status") != "source_match" or proof.get("score_effect") != "none":
            raise ValueError("source evidence unverified")
    except (ValueError, OSError, ImportError, KeyError, subprocess.SubprocessError):
        print(json.dumps({"status": "unknown", "score_effect": "none"}))
        return 2
    print(json.dumps({**proof, "reviewer_bundle": _PINS}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
