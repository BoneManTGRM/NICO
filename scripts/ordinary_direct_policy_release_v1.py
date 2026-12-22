"""Private NICO release preparation. No signing, registration or activation."""
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import re
from typing import TYPE_CHECKING

from nico import ordinary_direct_policy_v1 as policy

if TYPE_CHECKING:
    from scripts import ordinary_direct_policy_signer_v1 as signer


_POLICY_ID = "nico-local-scan-boundary"
_WITNESS = "tests/test_local_governance_service.py"
_WITNESS_BLOB = "ade157244e7833b9fa28ae5335e0aa550d338b34"
_SOURCE = "nico/local_scan_service.py"
_RULES = (
    ("scan-cli-forbidden", "legacy-cli", "cli", "forbid"),
    ("scan-config-required", "local-services", "local_runtime_config", "require"),
    ("scan-governance-required", "local-services", "local_governance_service", "require"),
    ("scan-store-required", "local-services", "local_store", "require"),
)


def _require(condition):
    if not condition:
        raise PermissionError("private_direct_policy_release_denied")


def _oid(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{40}", value) and value.strip("0")


def _member_oid(commit, path):
    from scripts import ordinary_architecture_review as review

    entry = review._git("ls-tree", "-z", commit, "--", path)
    meta, tab, name = entry.partition(b"\t")
    mode, kind, oid = meta.split()
    _require(tab and name == path.encode("ascii") + b"\0"
             and mode in (b"100644", b"100755") and kind == b"blob")
    return oid.decode("ascii")


def _local_scan_scope():
    components = {"local-scan": [_SOURCE]}
    rows = []
    for identifier, component, module, obligation in _RULES:
        target = f"nico/{module}.py"
        components.setdefault(component, []).append(target)
        rows.append(dict(rule=identifier, source_component="local-scan", source=_SOURCE,
                         target_component=component, target=target, base=f"nico.{module}",
                         direction="source_to_target", obligation=obligation,
                         applicability="applies", exceptions=[]))
    for entries in components.values():
        entries.sort()
    return components, rows


def prepare_local_scan_document(*, repository: str, commit: str, tree: str,
                                authority: str | None = None, version: str = "draft1",
                                valid_from: datetime | None = None,
                                valid_until: datetime | None = None) -> bytes:
    """Materialize proposal bytes from the tracked, authored NICO boundary.

    Supplying all three authority/window fields prepares bytes for approval;
    it does not establish that the principal or document has been approved.
    """
    from scripts import ordinary_architecture_review as review

    try:
        _require(type(repository) is str and repository.lower() == "bonemantgrm/nico"
                 and _oid(commit) and _oid(tree)
                 and review._git("rev-parse", "HEAD").strip() == commit.encode("ascii")
                 and review._git("rev-parse", commit + "^{tree}").strip() == tree.encode("ascii")
                 and _member_oid(commit, _WITNESS) == _WITNESS_BLOB
                 and type(version) is str and policy._ID.fullmatch(version))
        draft = authority is valid_from is valid_until is None
        _require(draft or (type(authority) is str and re.fullmatch(r"github:[1-9][0-9]*", authority)
                          and type(valid_from) is type(valid_until) is datetime
                          and valid_from.utcoffset() is not None and valid_until.utcoffset() is not None
                          and valid_from < valid_until and version != "draft1"))
        components, rows = _local_scan_scope()
        for path in ("nico/__init__.py", *(p for paths in components.values() for p in paths)):
            _member_oid(commit, path)
        header = dict(version=policy.VERSION, profile=policy.PROFILE, authority=authority,
                      policy_id=_POLICY_ID, policy_version=version, repository=repository,
                      commit_sha=commit, tree_sha=tree, components=components,
                      valid_from=None if draft else valid_from.isoformat(),
                      valid_until=None if draft else valid_until.isoformat(),
                      complete=not draft, rule_count=len(rows))
        return b"\n".join(review._encode(obj) for obj in (header, *rows))
    except Exception:
        raise PermissionError("private_local_scan_policy_preparation_denied") from None


def _scope(document):
    first, *rows = document.split(b"\n")
    header = policy.approval._document(first)
    components, expected = _local_scan_scope()
    _require(header["policy_id"] == _POLICY_ID and header["components"] == components
             and tuple(map(policy.approval._document, rows)) == tuple(expected))
    return header


def _reviewed_display(release, commit, tree):
    from scripts import ordinary_architecture_review as review
    from scripts import ordinary_conformance_display_v1 as display

    approved = release.conformance_sources
    _require(type(approved) is tuple and len(approved) == len(display._REQUIRED_SOURCES)
             and all(type(row) is tuple and len(row) == 2 and type(row[0]) is str for row in approved)
             and dict(approved).keys() == display._REQUIRED_SOURCES)
    source = review._study_source(commit, tree)
    for path, digest in approved:
        raw = review._read_git(source, "cat-file", "blob", f"{tree}:{path}")
        _require(sha256(raw).hexdigest() == digest)


def prepare_review_release(*, release, envelope: policy.SignedPolicy,
                           approval: "signer.ExactPolicyApproval"):
    """Return a release candidate; never update the installed release."""
    from scripts import ordinary_direct_policy_signer_v1 as signer

    try:
        _require(signer.verify_for_release(envelope, approval=approval, release=release) == 4
                 and release.direct_policy is None)
        _scope(envelope.document)
        _reviewed_display(release, approval.commit_sha, approval.snapshot_tree_sha)
        # Recheck the authorized review window after source verification.
        _require(signer.verify_for_release(envelope, approval=approval, release=release) == 4)
        return replace(release, direct_policy=envelope)
    except Exception:
        raise PermissionError("private_direct_policy_release_denied") from None


@dataclass(frozen=True, slots=True)
class _SourceIdentity:
    repository: str
    commit_sha: str
    snapshot_tree_sha: str


def activation_ready(release) -> bool:
    """Readback for an already selected release; does not load approval from a case."""
    from scripts import ordinary_direct_policy_signer_v1 as signer

    try:
        _require(type(release) is signer.sessions.Release)
        envelope = release.direct_policy
        _require(type(envelope) is policy.SignedPolicy and type(envelope.document) is bytes
                 and 0 < len(envelope.document) <= 64 * 1024)
        header = policy.approval._document(envelope.document.split(b"\n", 1)[0])
        if header["policy_id"] == _POLICY_ID:
            _scope(envelope.document)
        identity = _SourceIdentity(header["repository"], header["commit_sha"], header["tree_sha"])
        valid_until = policy.approval._instant(header["valid_until"])
        # The protected release supplies the authority and key, never the case.
        # This verifies the remaining declaration lifetime, not a case grant.
        pins = signer._release_separation(release, envelope.authority, envelope.verification_key)
        policy.inventory(envelope, pins, identity, valid_until)
        _reviewed_display(release, identity.commit_sha, identity.snapshot_tree_sha)
        policy.inventory(envelope, pins, identity, valid_until)
        return True
    except Exception:
        return False
