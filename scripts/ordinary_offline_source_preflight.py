#!/usr/bin/env python3
"""Offline NICO source-only check. No project code imported or executed.
Supply the reviewer checkout, a separate NICO Git directory/checkout and
independently established full snapshot commit + tree. No run inference.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PINS = {
    'ARCHITECTURE.md': 'b69531b3ca8b1e45d2fb06e8a2fba572549b80b39e9d4601f594e393d5bfdb63',
    'apps/web/app/start-job/page.tsx': '4422d2d70ab6d34a8e68346d4b7e6c3b372766daba61f38b2735452eac395b6b',
    'apps/web/app/assessment/assessmentRunPersistence.ts': '6c23dd003d217883dd77c8c7fedeffc875a03952db20bdae87c7920e408b8680',
    'apps/web/app/assessment/assessmentRunRequests.ts': '81b253b2f576f9372313b696f19a2ffa901ada6cf81a69ccdba1727efb48ad72',
}


class SourceMismatch(ValueError):
    """Bounded source-only failure reason without paths or Git output."""


def require(ok, reason):
    if not ok:
        raise SourceMismatch(reason)


def git(directory, *args, data=b''):
    return subprocess.run(
        ['/usr/bin/git', '--no-lazy-fetch', '--no-replace-objects',
         '--no-optional-locks', '--git-dir', str(directory),
         '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', *args],
        input=data, check=True, timeout=90, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C',
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
        'GIT_ALLOW_PROTOCOL': '', 'GIT_TERMINAL_PROMPT': '0'}).stdout


def check(directory, commit, tree, checkout=None, *, installed=None, single_revision=False, readonly=False):
    require(all(re.fullmatch('[0-9a-f]{40}', x) for x in (commit, tree)), 'full_pins_required')
    require(directory.is_dir(), 'git_directory_required')
    raw = git(directory, 'ls-tree', '-r', '-t', '-z', tree)
    require(raw.endswith(b'\0'), 'invalid_tree')
    expected = {commit: 'commit', tree: 'tree'}
    paths = {}
    for row in raw[:-1].split(b'\0'):
        meta, name = row.split(b'\t', 1)
        mode, kind, oid = meta.decode('ascii').split()
        require((mode, kind) in {('040000', 'tree'), ('100644', 'blob'), ('100755', 'blob')},
                'unsupported_member_mode')
        require(not set(name.split(b'/')).intersection({b'', b'.', b'..', b'.git'}), 'invalid_path')
        expected[oid] = kind
        if kind == 'blob':
            paths.setdefault(oid, []).append((name.decode('utf8'), mode))
    if single_revision:
        stored = git(directory, 'cat-file', '--batch-all-objects', '--batch-check=%(objectname)')
        require(stored.decode('ascii').splitlines() == sorted(expected), 'unexpected_snapshot_objects')
    # Verify all objects of this exact snapshot, not unrelated history.
    batch = git(directory, 'cat-file', '--batch', data=('\n'.join(expected)+'\n').encode())
    pos = 0
    hashes = {}
    reviewed = {}
    for oid, kind in expected.items():
        end = batch.index(b'\n', pos)
        head = batch[pos:end].decode('ascii')
        require(head.startswith(oid+' '+kind+' '), 'missing_or_wrong_object')
        size = int(head.split()[2])
        content = batch[end+1:end+1+size]
        pos = end+2+size
        require(batch[pos-1:pos] == b'\n' and hashlib.sha1(
            f'{kind} {size}\0'.encode()+content).hexdigest() == oid, 'object_hash_mismatch')
        if kind == 'commit':
            require(content.startswith(f'tree {tree}\n'.encode()), 'commit_tree_mismatch')
        for name, mode in paths.get(oid, []):
            if checkout:
                file = checkout / name
                require(file.resolve() == file and file.is_file() and file.read_bytes() == content
                        and bool(file.stat().st_mode & 0o100) == (mode == '100755'), 'reviewer_file_changed')
                if readonly:
                    require(os.statvfs(file).f_flag & os.ST_RDONLY, 'source_mount_writable')
            if installed is not None and (name in PINS or name.startswith(('nico/', 'scripts/'))):
                # The running image may lack .git, workflows and other files
                # excluded from the Docker context. All installed study code,
                # including producer dependencies, must match the exact tree.
                file = installed / name
                require(file.resolve() == file and file.is_file(), 'installed_member_missing')
                digest = hashlib.sha256(content).digest()
                require(hashlib.sha256(file.read_bytes()).digest() == digest, 'installed_member_changed')
                reviewed[name] = digest.hex()
            if name in PINS:
                require(size <= 128*1024, 'oversized_source')
                hashes[name] = hashlib.sha256(content).hexdigest()
    require(pos == len(batch), 'extra_object_bytes')
    if checkout:
        require(git(directory, 'rev-parse', 'HEAD').strip() == commit.encode(), 'reviewer_head_changed')
        require(git(directory, 'ls-files', '--stage', '-z') ==
                git(directory, 'ls-tree', '-r', '-z', '--format=%(objectmode) %(objectname) 0%x09%(path)', tree),
                'reviewer_index_changed')
        require(not git(directory, '--work-tree', str(checkout), 'ls-files', '--others', '-z'),
                'reviewer_extra_files')
    # A lower bound only. Never treat a file count as verified capture.
    skipped = {'.git', '.venv', 'venv', 'node_modules', '.next', 'dist', 'build',
               'vendor', 'coverage', 'coverage_html', '__pycache__'}
    python_files = sum(name.casefold().endswith('.py') and
                       skipped.isdisjoint(name.casefold().split('/'))
                       for members in paths.values() for name, _ in members)
    result = {'commit': commit, 'tree': tree, 'objects': len(expected),
            'python_paths': python_files,
            'files': sum(map(len, paths.values())), 'matched': sum(hashes.get(k)==v for k,v in PINS.items()),
            'differences': {k: hashes.get(k) for k,v in PINS.items() if hashes.get(k)!=v}}

    if installed is not None:
        require(reviewed and set(PINS) <= reviewed.keys(), 'installed_inventory_missing')
        for package in ('nico', 'scripts'):
            for member in (installed / package).rglob('*'):
                require(not member.is_symlink() and (member.is_dir() or str(member.relative_to(installed)) in reviewed),
                        'unexpected_installed_member')
        inventory = json.dumps(reviewed, sort_keys=True, separators=(',', ':')).encode()
        result.update(reviewed_files=len(reviewed), reviewed_sha256=hashlib.sha256(inventory).hexdigest())
    return result


def verify_source(reviewer, snapshot, commit, tree, *, installed=None, readonly=False):
    if installed is not None:
        study_layout(reviewer.absolute(), snapshot.absolute(), commit, readonly=readonly)
    root = reviewer.resolve(strict=True)
    source = snapshot.resolve(strict=True)
    if (source / '.git').is_dir():
        source = (source / '.git').resolve()
    directory = root / '.git'
    require(directory.resolve() == directory and not directory.samefile(source), 'distinct_stores_required')
    objects = [(d / 'objects').resolve(strict=True) for d in (directory, source)]
    require(not objects[0].samefile(objects[1])
            and not any((p / 'info/alternates').exists() for p in objects), 'shared_objects')
    # This private NICO proof assesses the exact reviewer release.
    assessed = check(source, commit, tree, single_revision=installed is not None)
    verified = check(directory, commit, tree, root, installed=installed,
                     single_revision=installed is not None, readonly=readonly)
    ok = verified['matched'] == assessed['matched'] == len(PINS) == 4
    # full_source_archive_profile_v1.MAX_SOURCE_FILES default plus the
    # entire hosted_assessment.MAX_TEXT_FILES allowance, even with no overlap.
    # The requester overflow lease cannot authorize a specialist start.
    shortfall = max(0, assessed['python_paths'] - (2500 + 90))
    return {'scope': 'offline_source_only', 'reviewer': verified, 'snapshot': assessed,
            'minimum_python_shortfall_at_specialist_defaults': shortfall,
            'status': 'source_match' if ok else 'source_review_required'}


def study_layout(reviewer, snapshot, commit, *, readonly):
    """Only the private single-revision handoff, never an arbitrary Git configuration."""
    for root in (reviewer, snapshot):
        require(root.is_dir() and root.resolve() == root, 'reviewer_missing' if root == reviewer else 'snapshot_missing')
        if readonly:
            require(os.statvfs(root).f_flag & os.ST_RDONLY, 'source_mount_writable')
    stores = []
    for directory in (reviewer / '.git', snapshot):
        index = {'index'} if directory != snapshot else set()
        require(directory.is_dir() and directory.resolve() == directory, 'git_directory_required')
        for path in (directory / 'refs', directory / 'objects', directory / 'objects' / 'pack'):
            require(path.resolve() == path and path.is_dir(), 'unsafe_git_member')
        # Reject alternates, worktree redirections, local configuration,
        # replacements, grafts, remotes, promisor packs and hook locations.
        allowed = {'HEAD', 'shallow', 'refs', 'objects'} | index
        require({p.name for p in directory.iterdir()} == allowed, 'unexpected_git_metadata')
        require(not any((directory / 'refs').iterdir()), 'unexpected_refs')
        require([p.name for p in (directory / 'objects').iterdir()] == ['pack'], 'unexpected_object_store')
        packs = list((directory / 'objects' / 'pack').glob('*.pack'))
        require(len(packs) == 1 and re.fullmatch('pack-[0-9a-f]{40}', packs[0].stem), 'snapshot_pack_required')
        pack = packs[0]
        require(set(pack.parent.iterdir()) == {pack, pack.with_suffix('.idx')}, 'snapshot_index_required')
        stores.append((pack.parent, pack, pack.with_suffix('.idx')))
        for path in (directory, *directory.rglob('*')):
            require(not path.is_symlink() and (path.is_dir() or path.is_file()), 'unsafe_git_member')
            if path.is_file():
                require(path.stat().st_nlink == 1, 'shared_git_member')
            if readonly:
                require(os.statvfs(path).f_flag & os.ST_RDONLY, 'source_mount_writable')
        for name in ('HEAD', 'shallow'):
            require((directory / name).read_bytes() == (commit + '\n').encode('ascii'), 'reviewer_head_changed')
        git(directory, 'verify-pack', str(pack.with_suffix('.idx')))
    require(not any(left.samefile(right) for left, right in zip(*stores)), 'shared_objects')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reviewer', type=Path)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('commit')
    parser.add_argument('tree')
    parser.add_argument('--installed', type=Path, help='also compare the installed source with a private single-revision handoff')
    a = parser.parse_args()
    # Offline replay cannot certify a later production read-only mount.
    proof = verify_source(a.reviewer, a.snapshot, a.commit, a.tree,
                          installed=a.installed.resolve(strict=True) if a.installed else None)
    print(json.dumps(proof, sort_keys=True))
    return 0 if proof['status'] == 'source_match' else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print('Preflight stopped:', str(exc) if isinstance(exc, SourceMismatch) else type(exc).__name__, file=sys.stderr)
        sys.exit(2)
