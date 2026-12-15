"""Offline audit of a custodian's predeclared, whole-case split.

The custodian supplies all development cases as excluded and attests to one
family_id across forks, derivatives and close variants, even across repositories.
Exact matches supplement that review. They cannot establish independent ancestry
or authenticate the supplied evaluator inputs. No labels or scores are used.
"""

import hashlib
import re
import unicodedata

_CASE = {"case_id", "family_id", "requested_split", "evidence"}
_SPLITS = ("calibration", "holdout", "excluded")
_EMPTY = hashlib.sha256(b"").hexdigest()


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not value.isprintable() or not value or value != value.strip():
        raise ValueError("invalid_split_identifier")
    return value


def family_key(value: object) -> str:
    return " ".join(unicodedata.normalize("NFKC", _identifier(value)).casefold().split())


def _repository(value: object) -> str:
    name = _identifier(value).casefold()
    name = re.sub(r"^(?:(?:https?://|ssh://git@)?github\.com/|git@github\.com:)", "", name)
    name = name.rstrip("/").removesuffix(".git")
    if not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", name):
        raise ValueError("expected_repository_owner_and_name")
    return name


def _digest(value: object, size: int) -> str:
    if (not isinstance(value, str) or len(value) != size
            or not re.fullmatch("[0-9a-f]+", value) or not value.strip("0")):
        raise ValueError("invalid_split_digest")
    return value


def _keys(evidence: dict | None, origin: dict | None = None):
    """Read only grouping fields from already verified evaluator projections."""
    if origin is not None:
        # Study custody binds a whole-case origin even on abstention.
        for field in ("repository", "tree_sha", "commit_sha"):
            value = origin[field]
            if evidence is not None and evidence["receipt"]["identity"][field] != value:
                raise ValueError("split_origin_mismatch")
            if evidence is None:
                yield field, _repository(value) if field == "repository" else _digest(value, 40)
    if evidence is None:
        return
    if not isinstance(evidence, dict) or evidence.get("version") != "nico.architecture-evaluator-input.v2":
        raise ValueError("invalid_split_evidence")
    receipt = evidence.get("receipt")
    identity = receipt.get("identity") if isinstance(receipt, dict) else None
    modules = evidence.get("source_modules")
    if not isinstance(identity, dict) or not isinstance(modules, dict):
        raise ValueError("missing_split_evidence")
    yield "repository", _repository(identity.get("repository"))
    for field in ("tree_sha", "commit_sha"):
        yield field, _digest(identity.get(field), 40)

    # Compare the full source multiset independently of paths and manifests
    # so renames and packaging changes cannot conceal identical source.
    contents = []
    for path, row in modules.items():
        if not isinstance(path, str) or not path or not isinstance(row, dict):
            raise ValueError("invalid_source_module")
        contents.append(_digest(row.get("sha256"), 64))
    nonempty = set(contents) - {_EMPTY}
    if nonempty:
        yield "contents", tuple(sorted(contents))
        # For edited variants require an identical path inventory plus a
        # shared nonempty digest. A shared boilerplate file alone is insufficient.
        paths = frozenset(path.casefold() for path in modules)
        for digest in sorted(nonempty):
            yield "layout_and_content", paths, digest
        # Detect a single changed, added or removed body even across moves.
        # Sum distinct content hashes for a linear-time grouping hint. Never
        # use this hint as evidence of origin. Require two shared bodies so
        # one common template cannot merge otherwise unrelated layouts.
        total = sum(int(digest, 16) for digest in nonempty)
        if len(nonempty) >= 2:
            yield "variant", len(nonempty), total
        if len(nonempty) >= 3:
            for digest in sorted(nonempty):
                yield "variant", len(nonempty) - 1, total - int(digest, 16)


def partition(cases: list[dict], *, origins: dict | None = None) -> dict[str, str]:
    """Validate the declaration or raise ValueError without moving any case.

    Requiring agreement on each shared key also enforces agreement along
    transitive chains, including any link to an excluded development case.
    """
    if not isinstance(cases, list):
        raise ValueError("expected_case_list")
    declared = {}
    owners = {("repository", "bonemantgrm/nico"): "excluded"}
    study_families = {}
    for case in cases:
        if not isinstance(case, dict) or set(case) != _CASE:
            raise ValueError("invalid_split_case")
        case_id = _identifier(case["case_id"])
        family = family_key(case["family_id"])
        split = case["requested_split"]
        if case_id in declared or split not in _SPLITS:
            raise ValueError("duplicate_case_or_invalid_split")
        declared[case_id] = split
        if owners.setdefault(("family", family), split) != split:
            raise ValueError("family_spans_splits")
        origin = None if origins is None else origins[case_id]
        if origins is not None and type(origin) is not dict:
            raise ValueError("missing_split_origin")
        for key in _keys(case["evidence"], origin):
            if owners.setdefault(key, split) != split:
                raise ValueError(f"split_conflict_on_{key[0]}")
            # A split can contain many revisions of one family. Different
            # labels on exact matches must not inflate independent support.
            # Layout and edit hints constrain splits, not family identity.
            if (split != "excluded" and key[0] in ("repository", "commit_sha", "tree_sha", "contents")
                    and study_families.setdefault(key, family) != family):
                raise ValueError(f"family_conflict_on_{key[0]}")
    if not {"calibration", "holdout"}.issubset(declared.values()):
        raise ValueError("calibration_and_holdout_required")
    return dict(sorted(declared.items()))
