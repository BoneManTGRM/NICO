"""Read-only comparison of two authenticated R2 lock-rule readbacks.

Callers must independently authenticate both complete responses from the same
EU account and bucket, pin the approved rule before mutation, and verify fresh
runtime authority separately. This module never calls Cloudflare, authorizes
a change, or signs a receipt.
"""

from hashlib import sha256
import json
import re


def _require(ok):
    if not ok:
        raise ValueError("fresh-archive-retention-readback-mismatch")


def _rules(response):
    _require(type(response) is dict and response.get("success") is True
             and response.get("errors") == [])
    result = response.get("result")
    _require(type(result) is dict and set(result) == {"rules"})
    rules = result["rules"]
    _require(type(rules) is list and len(rules) <= 1000)
    indexed = {}
    for rule in rules:
        _require(type(rule) is dict and set(rule) == {"id", "prefix", "enabled", "condition"})
        identifier = rule["id"]
        _require(type(identifier) is str and bool(identifier) and identifier not in indexed
                 and type(rule["prefix"]) is str and type(rule["enabled"]) is bool
                 and type(rule["condition"]) is dict)
        indexed[identifier] = rule
    return indexed


def _digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True, allow_nan=False).encode("ascii")
    return sha256(canonical).hexdigest()


def compare_readbacks(*, before, after, namespace, approved_id, approved_condition):
    """Return a digest of one exact scoped addition, not proof of authority."""
    _require(type(namespace) is str
             and re.fullmatch(r"fresh-architecture-[0-9a-f]{32}", namespace) is not None
             and type(approved_id) is str and bool(approved_id)
             and type(approved_condition) is dict)
    kind = approved_condition.get("type")
    if kind == "Age":
        seconds = approved_condition.get("maxAgeSeconds")
        _require(set(approved_condition) == {"type", "maxAgeSeconds"}
                 and type(seconds) is int and seconds > 0)
    else:
        _require(approved_condition == {"type": "Indefinite"})
    prefix = f"nico/fresh-architecture/{namespace}/"
    expected = {"id": approved_id, "prefix": prefix, "enabled": True,
                "condition": approved_condition}
    old, new = _rules(before), _rules(after)
    _require(approved_id not in old and set(new) == set(old) | {approved_id}
             and all(new[k] == v for k, v in old.items()) and new[approved_id] == expected)
    # A pre-existing enabled ancestor or descendant could silently make the
    # effective lock stricter than the isolated, approved rule.
    _require(not any(v["enabled"] and (prefix.startswith(v["prefix"])
                 or v["prefix"].startswith(prefix)) for v in old.values()))
    return _digest({"kind": "nico-fresh-archive-retention-comparison-v1",
                    "previous_rules_sha256": _digest(old), "added_rule": expected,
                    "observed_rules_sha256": _digest(new)})
