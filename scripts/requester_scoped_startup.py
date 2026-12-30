"""Materialize an opt-in, exact-commit requester delegation before web workers start."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Mapping

RAW = "NICO_REQUESTER_SCOPED_POLICY_JSON"
POLICY = "NICO_REQUESTER_ISSUER_POLICY_FILE"
PINNED = "NICO_REQUESTER_REQUIRE_PINNED_ADMISSION"
APP_ID = "NICO_REQUESTER_GITHUB_APP_ID"
CLOSED_FLAGS = (
    "NICO_REQUESTER_PREFILL_ENABLED",
    "NICO_REQUESTER_HANDOFF_ENABLED",
    "NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED",
)


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate policy key")
        result[key] = value
    return result


def prepare(argv: list[str], env: Mapping[str, str], private_root=None):
    if not argv:
        raise SystemExit("expected serving command")
    # A disabled or misconfigured callback can still receive a query string.
    argv = [*argv, "--no-access-log"]
    child = dict(env)
    raw = child.pop(RAW, None)
    if raw is None:
        return argv, child
    try:
        if (
            len(raw.encode("utf-8")) > 4096
            or child.get(POLICY)
            or child.get(PINNED) != "1"
            or child.get("NICO_REQUESTER_PILOT_ONLY", "0") != "0"
        ):
            raise ValueError("invalid scoped startup configuration")
        from nico.self_serve_candidate.issuer_policy import IssuerPolicy

        document = json.loads(raw, object_pairs_hook=_no_duplicate_keys)
        policy = IssuerPolicy.model_validate(document)
        if policy.policy != "ordinary-zero-review-en-es-MX-v1" or str(policy.app_id) != child.get(APP_ID):
            raise ValueError("not an exact ordinary delegation")
        with tempfile.NamedTemporaryFile(
            dir=private_root, prefix="nico-requester-", suffix=".json",
            delete=False, mode="wb",
        ) as output:
            try:
                output.write(policy.model_dump_json(exclude_none=True).encode("utf-8"))
                output.flush()
            except BaseException:
                Path(output.name).unlink(missing_ok=True)
                raise
        child[POLICY] = output.name
        return argv, child
    except (ValueError, OSError, RecursionError):
        # Never fall back to an unpinned route when an explicit value is invalid.
        child.pop(POLICY, None)
        child.update(dict.fromkeys(CLOSED_FLAGS, "0"))
        return argv, child


def main():
    command = sys.argv[1:]
    # Neither half of a misconfigured qualification launch may reach the app.
    mode = os.environ.get("NICO_REQUESTER_TLS_QUALIFY", "0")
    if mode != "0" or "--closed-requester-tls" in command:
        try:
            if (mode == "1" and command == ["--closed-requester-tls"]
                    and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
                import runpy
                runpy.run_path("/app/scripts/requester_tls_closed.py")["qualify"]()
                os._exit(0)
        except BaseException:
            pass
        os._exit(1)
    receipt = None
    if os.getenv("NICO_REQUESTER_SAME_ORIGIN", "0") != "0":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from nico.self_serve_candidate.requester_origin import listener_options
        options, receipt = listener_options(command)
        command = command + options
    argv, env = prepare(command, os.environ)
    if receipt:
        env["NICO_REQUESTER_BOOT_RECEIPT"] = receipt
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    main()
