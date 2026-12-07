"""Materialize an opt-in, exact-commit requester delegation before web workers start."""
from __future__ import annotations

from ipaddress import ip_network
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


def _uses_server_env_file(argv, env):
    return bool(env.get("UVICORN_ENV_FILE")) or any(
        arg.partition("=")[0] == "--env-file" for arg in argv
    )


def _restricted_forwarded_peers(argv, env):
    if _uses_server_env_file(argv, env):
        return False
    # Use an explicit server setting. A higher-priority spelling may agree with
    # it, but a conflicting override cannot qualify this launch.
    peers = env.get("FORWARDED_ALLOW_IPS", "")
    if env.get("UVICORN_FORWARDED_ALLOW_IPS", peers) != peers:
        return False
    for index, arg in enumerate(argv):
        option, equals, value = arg.partition("=")
        if option == "--forwarded-allow-ips":
            if not equals:
                value = argv[index + 1] if index + 1 < len(argv) else ""
            if value != peers:
                return False
    try:
        for peer in peers.split(","):
            network = ip_network(peer.strip())
            address = network.network_address
            if (network.prefixlen != network.max_prefixlen or "%" in peer
                    or address.is_unspecified or address.is_multicast):
                return False
    except ValueError:
        return False
    return True


def requester_mount_cli_configured(argv, env, *, pilot):
    # Negative configuration check for the two documented Uvicorn commands.
    # This has no information about a connection or the identity of its peer.
    target = ("scripts.requester_pilot:create_app" if pilot
              else "nico.api.specialist_ship_ready_bootstrap:app")
    return (len(argv) >= 2 and Path(argv[0]).name == "uvicorn" and argv[1] == target
            and RAW not in env and _restricted_forwarded_peers(argv, env))


def prepare(argv: list[str], env: Mapping[str, str], private_root=None):
    if not argv:
        raise SystemExit("expected serving command")
    # A disabled or misconfigured callback can still receive a query string.
    argv = [*argv, "--no-access-log"]
    child = dict(env)
    raw = child.pop(RAW, None)
    # A server env-file is loaded after this wrapper. Keep a missing mount
    # flag closed and decline an opt-in whose final configuration is unknown.
    if "NICO_REQUESTER_PREFILL_ENABLED" not in child and _uses_server_env_file(argv, child):
        child["NICO_REQUESTER_PREFILL_ENABLED"] = "0"
    try:
        if child.get("NICO_REQUESTER_PREFILL_ENABLED") == "1":
            restricted = _restricted_forwarded_peers(argv, child)
            print(f"requester_forwarded_peer_list_restricted={str(restricted).lower()}",
                  file=sys.stderr, flush=True)
            if not restricted:
                raise ValueError("requester forwarding configuration unavailable")
        if raw is None:
            return argv, child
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
    argv, env = prepare(sys.argv[1:], os.environ)
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    main()
