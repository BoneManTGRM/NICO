"""Release-selected direct Python policy. No imports, labels or scores as inputs."""
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from keyword import iskeyword
import re

from nico import ordinary_architecture_approval as approval
from nico import ordinary_architecture_receipt as projection


VERSION = "nico.ordinary-architecture-conformance.direct-policy.v1"
PROFILE = "explicit-python-packages.v1"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_HEADER = {"version", "profile", "authority", "policy_id", "policy_version", "repository",
           "commit_sha", "tree_sha", "valid_from", "valid_until", "components", "complete", "rule_count"}
_FIELDS = {"rule", "source", "source_component", "target", "target_component", "base", "direction",
           "obligation", "applicability", "exceptions"}


@dataclass(frozen=True, slots=True, repr=False)
class SignedPolicy:
    """Only an independently approved release supplies these pins and original bytes."""
    authority: str
    verification_key: bytes
    document_sha256: str
    document: bytes
    signature: bytes


def _require(condition):
    if not condition:
        raise ValueError("direct_policy_unverified")


def _membership(components):
    # The signed map supplies membership. Paths only check Python spelling.
    _require(type(components) is dict and components)
    owners = {}
    for component, paths in components.items():
        _require(_ID.fullmatch(component) and type(paths) is list and paths == sorted(paths) and paths)
        for path in paths:
            _require(type(path) is str and path.isascii() and len(path) <= 192 and path.endswith(".py")
                     and all(p.isidentifier() and not iskeyword(p) for p in path[:-3].split("/"))
                     and path.casefold() not in owners)
            owners[path.casefold()] = (component, path)
    return owners


def _population(header, documents, pin):
    owners = _membership(header["components"])
    policy = header["policy_id"] + "@" + header["policy_version"]
    rules, pairs = [], set()
    previous = ""
    for line, raw in enumerate(documents, 2):
        row = approval._document(raw)
        _require(row.keys() == _FIELDS and _ID.fullmatch(row["rule"]) and row["rule"] > previous)
        previous = row["rule"]
        source, target = row["source"], row["target"]
        for key in ("source", "target"):
            path = row[key]
            _require(owners.get(path.casefold()) == (row[key + "_component"], path))
        # One opportunity per ordered pair, including exclusions and required
        # imports with no observed site. No implicit precedence or overrides.
        _require(source != target and (source, target) not in pairs
                 and row["direction"] == "source_to_target" and row["obligation"] in ("require", "forbid"))
        pairs.add((source, target))
        base = target[:-3].removesuffix("/__init__").replace("/", ".")
        _require(row["base"] == base and "/" in target)
        if row["applicability"] == "applies":
            _require(row["exceptions"] == [] and "/" in source)
        else:
            _require(row["applicability"] == "excluded"
                     and row["exceptions"] in (["explicit_scope_exclusion"], ["single_file_no_layer_rule"]))
        rules.append({**row, "policy": policy, "policy_sha256": pin, "policy_lines": [line]})
    return policy, rules


def _message(document):
    return VERSION.encode("ascii") + b"\0" + document


def _declaration(document, document_sha256, authority, repository, commit_sha, tree_sha, expires_at):
    """Shared canonical declaration gate for release preparation and consumption."""
    # No final LF. One canonical object per line gives a physical policy
    # locator even for an obligation absent from the measured source tree.
    first, *documents = document.split(b"\n")
    header = approval._document(first)
    _require(header.keys() == _HEADER and header["version"] == VERSION and header["profile"] == PROFILE
             and header["authority"] == authority
             and _ID.fullmatch(header["policy_id"]) and _ID.fullmatch(header["policy_version"])
             and header["repository"] == repository and repository.lower() == "bonemantgrm/nico"
             and header["commit_sha"] == commit_sha and header["tree_sha"] == tree_sha
             and approval._instant(header["valid_from"]) <= datetime.now(UTC) < expires_at
             <= approval._instant(header["valid_until"]) and header["complete"] is True
             and type(header["rule_count"]) is int and header["rule_count"] == len(documents) <= 48)
    return _population(header, documents, document_sha256)


def inventory(signed, pins, run, expires_at):
    """Authenticate a complete canonical JSON-lines declaration before case access.

    No trust material is read from the audited tree. Absence is explicit.
    A supplied but invalid, stale or misbound declaration denies the read.
    """
    if signed is None:
        return ({"version": VERSION, "status": "missing_declaration",
                 "binding_sha256": projection._digest([VERSION, None]),
                 "population_sha256": projection._digest([])}, [])

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _require(type(signed) is SignedPolicy and re.fullmatch(r"github:[1-9][0-9]*", signed.authority)
             and signed.authority not in (pins.owner, pins.reviewer, pins.session_issuer)
             and type(signed.verification_key) is bytes and len(signed.verification_key) == 32
             and any(signed.verification_key)
             and signed.verification_key not in (pins.owner_key, pins.reviewer_key, pins.issuer_key)
             and type(signed.document) is bytes and 0 < len(signed.document) <= 64 * 1024
             and type(signed.signature) is bytes and len(signed.signature) == 64
             and sha256(signed.document).hexdigest() == signed.document_sha256)
    Ed25519PublicKey.from_public_bytes(signed.verification_key).verify(
        signed.signature, _message(signed.document))
    policy, rules = _declaration(
        signed.document, signed.document_sha256, signed.authority,
        run.repository, run.commit_sha, run.snapshot_tree_sha, expires_at,
    )
    binding = projection._digest([VERSION, signed.authority, signed.verification_key.hex(),
                                  signed.document_sha256, signed.signature.hex()])
    return ({"version": VERSION, "status": "authenticated", "policy": policy,
             "policy_sha256": signed.document_sha256, "binding_sha256": binding,
             "population_sha256": projection._digest(rules)}, rules)
