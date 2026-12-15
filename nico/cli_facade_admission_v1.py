"""Private comparison of two trusted same-revision CLI source readers.

The caller supplies the fresh results of the protected AST and token readers,
not serialized requester assertions. Agreement is not producer authentication,
a runtime check, an architectural grade, a release decision or a review signoff.
"""
from __future__ import annotations

import hashlib
import json

VERSION = "nico.cli-facade-import-admission.v1"
_SCOPE = "NICO CLI facade positive import literals only"
_CONTRACT = "tests/test_cli_compatibility_facade.py"
_FACADE = "nico/cli.py"
# Inclusive 1-based UTF-8 lines including their original LF terminators.
_FUNCTION_SHA256 = "9290f651da8d999d9765378c52a0695f9d65690e75bbafdc1ccb0fe2ebaff9b9"  # 16-39
_RULES_SHA256 = "495a21f674307854cd1ab6cb77858dbcc1cd5ace33d2addfad13d026bc414cac"  # 19-26
# Positive policy locator, observed facade location, literal. No exclusion rules.
_REQUIRED = (
    (19, 6, "from nico.cli_entrypoint import main"),
    (20, 56, "from nico.local_store import DEFAULT_POLICY, LocalStore"),
    (21, 23, "from nico.local_scan_engine import ("),
    (22, 49, "from nico.local_scan_service import ensure_test_lab, run_scan, scan_drift_demo, scan_test_lab"),
    (23, 50, "from nico.local_scoring_repair_service import ("),
    (24, 9, "from nico.local_reporting_service import ("),
    (25, 57, "from nico.local_verification_service import ("),
    (26, 8, "from nico.local_memory_service import memory_summary as _memory_summary"),
)


def _identity() -> dict:
    return {
        "scope": _SCOPE,
        "repository": "BoneManTGRM/NICO",
        "revision": "3651e708d577bd935381ecfa955af41b23ce75df",
        "tree": "3c05b2192f3594970237e0ecf2adaf5cbf226ac0",
        "contract_function": "test_cli_module_is_a_compatibility_facade_not_an_operational_monolith",
        "blobs": {
            _CONTRACT: {
                "git_oid": "bfc3d069a9cf2fb31572f76c65378b9f898ef8a4",
                "sha256": "ac35f84fbd73b012ef8adfff6f4ea40cb76835c549df0693f9fe39013791b40e",
            },
            _FACADE: {
                "git_oid": "db776c69a3416a3d7d137b82122c8a8977da619e",
                "sha256": "6922e571c87eebf26d456d4c0dae42ec2fd23124004961e383aed04ab0cc9982",
            },
        },
    }


def _validated_rows(result: object) -> dict | None:
    identity = _identity()
    if type(result) is not dict or set(result) != {*identity, "observations"}:
        return None
    if any(result[key] != value for key, value in identity.items()):
        return None
    rows = result["observations"]
    if type(rows) is not list or len(rows) != len(_REQUIRED):
        return None
    found = {}
    for row in rows:
        if type(row) is not dict or set(row) != {
            "contract_line", "required_literal", "module", "literal_present", "observed_import_lines"
        }:
            return None
        line, sites = row["contract_line"], row["observed_import_lines"]
        if (type(line) is not int or line in found or row["literal_present"] is not True
                or type(sites) is not list or len(sites) != 1 or type(sites[0]) is not int
                or type(row["module"]) is not str or type(row["required_literal"]) is not str):
            return None
        found[line] = (sites[0], row["module"], row["required_literal"])
    return found


def admit_cli_facade_imports(*, ast_replay: object, token_replay: object) -> dict:
    """Compare occurrence sets without losing duplicates or widening the claim."""
    unknown = {"version": VERSION, "scope": _SCOPE, "status": "unknown", "score_effect": "none"}
    if ast_replay is token_replay:
        return unknown
    ast_rows = _validated_rows(ast_replay)
    token_rows = _validated_rows(token_replay)
    expected = {line: (site, literal.split()[1], literal) for line, site, literal in _REQUIRED}
    if ast_rows != token_rows or ast_rows != expected:
        return unknown
    observations = [
        {"contract_line": line, "required_literal": literal, "module": module,
         "literal_present": True, "observed_import_lines": [site]}
        for line, (site, module, literal) in sorted(ast_rows.items())
    ]
    report = {**_identity(), "observations": observations}
    digest = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        **unknown, **report, "status": "source_match",
        "contract_function_sha256": _FUNCTION_SHA256, "positive_assertions_sha256": _RULES_SHA256,
        "canonical_replay_sha256": digest,
    }
