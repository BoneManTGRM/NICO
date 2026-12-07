"""Validate supplied GitHub metadata against independently supplied NICO source pins."""
from collections.abc import Mapping
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class NicoGitHubSourcePin:
    revision: str
    root_tree: str

    def __post_init__(self) -> None:
        for oid in (self.revision, self.root_tree):
            if not isinstance(oid, str) or re.fullmatch(r"[0-9a-f]{40}", oid) is None or oid == "0" * 40:
                raise ValueError("invalid_nico_github_source_pin")

    def check_public_repository(self, repository: Mapping[str, object]) -> None:
        # Both native image release workflows bind this repository ID.
        repo_id = repository.get("id")
        if (type(repo_id) is not int or repo_id != 1282576027
                or repository.get("full_name") != "BoneManTGRM/NICO"
                or repository.get("private") is not False):
            raise ValueError("nico_github_repository_mismatch")

    def check_commit(self, commit: Mapping[str, object]) -> None:
        metadata = commit.get("commit")
        tree = metadata.get("tree") if isinstance(metadata, Mapping) else None
        if (commit.get("sha") != self.revision or not isinstance(tree, Mapping)
                or tree.get("sha") != self.root_tree):
            raise ValueError("nico_github_commit_mismatch")

    def check_recursive_tree(self, tree: Mapping[str, object]) -> None:
        entries = tree.get("tree")
        if (tree.get("sha") != self.root_tree or tree.get("truncated") is not False
                or not isinstance(entries, list) or not entries):
            raise ValueError("nico_github_tree_mismatch")
        for entry in entries:
            oid = entry.get("sha") if isinstance(entry, Mapping) else None
            if not isinstance(oid, str) or re.fullmatch(r"[0-9a-f]{40}", oid) is None or oid == "0" * 40:
                raise ValueError("nico_github_tree_entry_mismatch")
