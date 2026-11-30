"""Verify the frozen NICO-authored Qt corpus without fetching a repository."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from verify_qt_translation_corpus import Corpus, verify


OWNED = Corpus("BoneManTGRM/NICO", "58bf2b84444e0a440c955aed2e07932d7cd95af1", "9b419bcc4088b9fca33f9da315d991b65b45a48b")
MANIFEST_SHA256 = "0048b6c084a3ae0d9fbbb51e455d1186dd5ddcb039a32e422bf4bc67592eb1e2"
INVENTORY_SHA256 = "e4cc6c7831a837ddfb321ce5d635aa64ea9760e21a7c11310352d8aa78987cac"


def generate(root: Path) -> Path:
    source = root / "corpus"
    source.mkdir()
    locale = source / "i18n"
    locale.mkdir()
    members = []
    for index in range(101):
        # Original messages exercise multilingual text, plural forms and both
        # supported XML formats at the same file population as the prior gate.
        version = "2.0" if index % 2 else "2.1"
        language = "es_MX" if index % 2 else "en"
        xml = (
            f'<TS version="{version}" language="{language}"><context><name>NICO</name>'
            f'<message numerus="yes"><source>%n private edition {index}</source>'
            '<translation><numerusform>%n edición</numerusform>'
            '<numerusform>%n ediciones</numerusform></translation></message></context></TS>\n'
        )
        raw = (b"\xff\xfe" + xml.encode("utf-16le")) if index % 3 == 0 else xml.encode("utf-8")
        file = locale / f"message-{index:03}.ts"
        file.write_bytes(raw)
        header = b"blob " + str(len(raw)).encode("ascii") + b"\0"
        members.append({"path": file.relative_to(source).as_posix(), "size_bytes": len(raw),
                        "git_blob_sha1": hashlib.sha1(header + raw, usedforsecurity=False).hexdigest()})

    assets = source / "assets"
    assets.mkdir()
    for index in range(2942):
        (assets / f"note-{index:04}.txt").write_bytes(f"NICO owned sample {index}\n".encode())
    identity = {"GIT_AUTHOR_NAME": "NICO", "GIT_AUTHOR_EMAIL": "fixture@localhost",
                "GIT_COMMITTER_NAME": "NICO", "GIT_COMMITTER_EMAIL": "fixture@localhost",
                "GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "PATH": os.environ["PATH"]}
    for args in (["init", "-q", "--object-format=sha1", "--template=", "-b", "main"],
                 ["add", "--all"], ["commit", "-qm", "NICO owned Qt corpus"]):
        subprocess.run(["git", "-C", str(source), *args], env=identity, check=True)
    manifest = {"schema": "nico.qt-corpus-manifest.v1", "repository": OWNED.repository,
                "commit_sha": OWNED.commit, "tree_sha": OWNED.tree,
                "expected_translation_files": len(members), "files": members}
    path = root / "manifest.json"
    path.write_bytes(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return path


def verify_owned(source: Path, manifest: Path) -> dict:
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != MANIFEST_SHA256:
        raise ValueError("owned Qt manifest identity mismatch")
    result = verify(source, manifest, corpus=OWNED)
    # The classifier sees ignored files and empty directories that Git status omits.
    if result["inventory_sha256"] != INVENTORY_SHA256:
        raise ValueError("owned Qt classification inventory mismatch")
    return result


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="nico-owned-qt-") as tmp:
        root = Path(tmp)
        manifest = generate(root)
        result = verify_owned(root / "corpus", manifest)
        print(json.dumps({key: result[key] for key in (
            "status", "repository", "commit_sha", "tree_sha", "verified_original_blobs", "verified_files",
            "manifest_sha256", "inventory_sha256", "complete_blob_inventory_sha256")}))


if __name__ == "__main__":
    main()
