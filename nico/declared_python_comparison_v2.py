"""Compare canonical private rows against the predeclared oracle, never against a vote.

Adapted from the retained Atlas structural comparator cb7e9171d86275ea.
Authentication, opening and source reconstruction precede comparison.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re


RULES = ("scan-cli-forbidden", "scan-config-required", "scan-governance-required", "scan-store-required")
ROLES = ("conforming", "forbidden", "missing_required", "uncertain", "holdout")
SITES = ("direct_lines", "uncertain_lines", "dynamic_lines")
IDS = ("commit_sha", "tree_sha", "source_blob", "source_sha256", "witness_blob",
       "evidence_sha256", "inventory_sha256")
POLICY = "nico.declared-python.v2"
PROFILE = "controlled-verification.v1"
REPOSITORY = "BoneManTGRM/NICO"
CONTROLLED = "controlled_owned_never_deploy"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def utc(text):
    require(type(text) is str and text.endswith("Z"), "UTC required")
    value = datetime.fromisoformat(text[:-1] + "+00:00")
    require(value.tzinfo is timezone.utc and stamp(value) == text, "noncanonical time")
    return value


def stamp(value):
    require(type(value) is datetime and value.tzinfo is timezone.utc, "UTC required")
    return value.isoformat().replace("+00:00", "Z")


def digest(raw):
    return sha256(raw).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def document(raw, expected=None):
    def unique(pairs):
        out = dict(pairs)
        require(len(out) == len(pairs), "duplicate field")
        return out

    require(type(raw) is bytes and 0 < len(raw) <= 262144, "missing or oversized document")
    require(expected is None or digest(raw) == expected, "document changed")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(type(data) is dict, "expected object")
    encode(data)  # reject nonfinite values
    return data


def identifier(value, width=64):
    return (type(value) is str and len(value) == width and bool(value.strip("0"))
            and bool(re.fullmatch("[a-f0-9]+", value)))


def sites(rows):
    require(type(rows) is list and len(rows) == 4, "expected four rule rows")
    for key, row in zip(RULES, rows, strict=True):
        require(type(row) is dict and set(row) == {"id", "outcome", *SITES}
                and row["id"] == key and row["outcome"] in ("pass", "violation", "unresolved"),
                "bad rule identity or disposition")
        for field in SITES:
            val = row[field]
            require(type(val) is list and all(type(n) is int and n > 0 for n in val)
                    and sorted(set(val)) == val, key + " noncanonical sites")
    return rows


def match(expected, primary, countercheck):
    for name, observed in (("primary", primary), ("countercheck", countercheck)):
        for wanted, actual in zip(sites(expected), sites(observed), strict=True):
            require(wanted == actual, name + " differs from frozen oracle for " + wanted["id"])


def population(cases, roles=ROLES):
    require(type(cases) is dict and set(cases) == set(roles), "case set mismatch")
    for role in roles:
        case = cases[role]
        require(set(case) == {*IDS, "origin", "members", "expected"}, "wrong case fields")
        require(case["origin"] == ("natural" if role == "conforming" else CONTROLLED), "origin mismatch")
        for field in IDS:
            require(identifier(case[field], 64 if field.endswith("sha256") else 40), "bad " + field)
        states = [row["outcome"] for row in sites(case["expected"])]
        if role == "conforming":
            require(states == ["pass"] * 4, "wrong natural expectation")
        if role == "forbidden":
            require(states[0] == "violation", "forbidden edge missed")
        if role == "missing_required":
            require("violation" in states[1:], "required edge not missing")
        if role == "uncertain":
            require(states == ["unresolved"] * 4, "uncertainty not preserved")
    for field in IDS:
        if field != "witness_blob":
            require(len({case[field] for case in cases.values()}) == len(roles), "duplicate " + field)


def compare(cases, results, roles=ROLES):
    population(cases, roles)
    require(type(results) is dict and set(results) == set(roles), "missing or surplus result")
    for role in roles:
        case, row = cases[role], results[role]
        require(set(row) == {*IDS, "origin", "members", "primary", "countercheck", "complete"}
                and all(case[key] == row[key] for key in (*IDS, "origin", "members")),
                "evidence identity changed")
        require(row["complete"] is True, "incomplete source examination")
        match(case["expected"], row["primary"], row["countercheck"])
    return len(roles) * len(RULES)
