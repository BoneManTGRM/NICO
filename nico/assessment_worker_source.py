"""Anonymous GitHub adapter for the exact, already-authorized input population.

The GitHub HTTPS commit/tree responses establish membership; independently
frozen SHA256 values bind original blob bytes. This is not a local Git-object
verification receipt, a full checkout, or proof of an analyzed denominator.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import multiprocessing
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
import time
from urllib.parse import quote, urlsplit

import requests

from nico.assessment_cpp_production_selection import requester_source_repository_id
from nico.assessment_worker_consumer import _unique_object

MAX_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_EXPANDED_BYTES = 128 * 1024 * 1024
ARCHIVE_MINIMUM_POPULATION = 32
MAX_ATTRIBUTE_FILES = 64
MAX_EXPORT_SUBST_FILES = 32


def _archive_originals(name, revision, stage, entries, checkpoint, deadline, download, *, blob_api=None):
    """Plan exact-blob acquisition before reading an export-substituted archive.

    Only literal relative export-subst paths are supported. Other attribute
    syntax never grants an exception to archive verification. Originals and
    attribute declarations must match the pinned tree; no repository code runs.
    """
    attributes = sorted(p for p in entries if PurePosixPath(p).name == '.gitattributes')
    if len(attributes) > MAX_ATTRIBUTE_FILES:
        raise ValueError('worker_source_attributes_budget')
    requests_made = 0

    def original(path, maximum):
        nonlocal requests_made
        if (not path or len(path) > 1000 or path.startswith('/') or ':' in path or '\\' in path
                or PurePosixPath(path).as_posix() != path
                or any(p in {'.', '..', '.git'} for p in path.split('/'))
                or any(ord(c) < 32 or ord(c) == 127 for c in path)):
            raise ValueError('worker_source_archive_path_invalid')
        entry = entries[path]
        size = entry.get('size')
        if (entry.get('type') != 'blob' or entry.get('mode') not in {'100644', '100755'}
                or type(size) is not int or not 0 <= size <= maximum):
            raise ValueError('worker_source_type_or_size_invalid')
        output = stage / ('original-' + str(requests_made))
        url = (blob_api + 'blobs/' + entry['sha'] if blob_api is not None else
               'https://raw.githubusercontent.com/' + name + '/' + revision + '/' + quote(path, safe='/'))
        download(url, output, limit=max(1, size), checkpoint=checkpoint, deadline=deadline)
        requests_made += 1
        if output.is_symlink() or not output.is_file() or output.stat().st_size != size:
            raise ValueError('worker_source_digest_mismatch')
        raw = output.read_bytes()
        digest = hashlib.sha1(b'blob ' + str(size).encode() + b'\0' + raw, usedforsecurity=False).hexdigest()
        if digest != entry.get('sha'):
            raise ValueError('worker_source_digest_mismatch')
        return raw

    paths = set()
    for attribute in attributes:
        raw = original(attribute, 65536)
        try:
            lines = raw.decode('utf-8').splitlines()
        except UnicodeError:
            raise ValueError('worker_source_attributes_invalid') from None
        for line in lines:
            fields = line.split()
            if len(fields) < 2 or 'export-subst' not in fields[1:]:
                continue
            literal = fields[0]
            # Deliberately do not interpret globs, quoting, macros or traversal.
            if (not re.fullmatch(r'[A-Za-z0-9_.\-/]+', literal)
                    or literal.startswith('/') or any(p in {'', '.', '..', '.git'} for p in literal.split('/'))):
                continue
            path = (PurePosixPath(attribute).parent / literal).as_posix()
            if path in entries:
                paths.add(path)
            if len(paths) > MAX_EXPORT_SUBST_FILES:
                raise ValueError('worker_source_export_subst_budget')
    originals = {path: original(path, MAX_BYTES) for path in sorted(paths)}
    return originals, requests_made


def _download_child(url, destination, limit):
    session = requests.Session()
    session.trust_env = False
    response = None
    try:
        parsed = urlsplit(url)
        accept = 'application/octet-stream' if parsed.netloc == 'codeload.github.com' else 'application/vnd.github+json'
        if parsed.netloc == "api.github.com" and re.fullmatch(r"/repositories/[1-9][0-9]*/git/blobs/[0-9a-f]{40}", parsed.path):
            accept = "application/vnd.github.raw+json"
        response = session.get(url, headers={'Accept': accept,
            'Accept-Encoding': 'identity'}, timeout=(2, 5), allow_redirects=False, stream=True)
        if response.status_code != 200 or response.headers.get('Content-Encoding', 'identity') != 'identity':
            raise ValueError('worker_source_http_rejected')
        size = 0
        with Path(destination).open('xb') as handle:
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > limit:
                    raise ValueError('worker_source_budget_exceeded')
                handle.write(chunk)
    except Exception:
        Path(destination).unlink(missing_ok=True)
        # No response content or exception (which may contain URLs) is logged.
    finally:
        if response is not None:
            response.close()
        session.close()


def download_public(url, destination, *, limit, checkpoint, deadline):
    parsed = urlsplit(url)
    archive = parsed.netloc == 'codeload.github.com'
    maximum = MAX_ARCHIVE_BYTES if archive else MAX_BYTES
    if (parsed.scheme != 'https' or parsed.netloc not in {
                'api.github.com', 'raw.githubusercontent.com', 'codeload.github.com'}
            or parsed.fragment or type(limit) is not int or not 1 <= limit <= maximum
            or (archive and (parsed.query or not re.fullmatch(
                r'/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+/tar\.gz/[0-9a-f]{40}', parsed.path)))):
        raise ValueError('worker_source_request_invalid')
    checkpoint()
    deadline = min(deadline, time.monotonic() + 30)
    process = multiprocessing.get_context('spawn').Process(target=_download_child, args=(url, destination, limit))
    complete = False
    try:
        process.start()
        while process.is_alive():
            checkpoint()
            if time.monotonic() >= deadline:
                raise ValueError('worker_source_deadline')
            process.join(0.1)
        checkpoint()
        if (time.monotonic() >= deadline or process.exitcode != 0 or not destination.is_file()
                or destination.is_symlink() or destination.stat().st_size > limit):
            raise ValueError('worker_source_download_failed')
        complete = True
    finally:
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
                process.join(0.25)
            if process.is_alive():
                process.kill()
            process.join(1)
            process.close()
        # A terminated child cannot recreate a partial file after cleanup.
        if not complete:
            destination.unlink(missing_ok=True)


def _archive_fits(entries, maximum):
    """An archive contains the whole tree, not just the selected population."""
    total = 0
    for entry in entries.values():
        if entry.get('type') in {'tree', 'commit'}:
            continue
        size = entry.get('size')
        if (entry.get('type') != 'blob' or type(size) is not int
                or not 0 <= size <= maximum):
            return False
        total += size
        if total > maximum:
            return False
    return True


def _materialize_archive(name, revision, stage, entries, population, inputs,
                         checkpoint, deadline, download, *, blob_api=None):
    """Stream a pinned GitHub archive; never extract paths, links or special files.

    Regular members use tree-verified archive bytes, except declared export-subst
    paths which use separately tree-verified originals. Only selected bytes are
    written, with an independent SHA256 check. Tar padding, extended headers and trailing data share one expansion
    budget. No failed archive silently falls back to a different acquisition.
    """
    originals, extra_requests = _archive_originals(name, revision, stage, entries, checkpoint, deadline, download, blob_api=blob_api)
    archive_path = stage / 'source.tar.gz'
    url = 'https://codeload.github.com/' + name + '/tar.gz/' + revision
    download(url, archive_path, limit=MAX_ARCHIVE_BYTES, checkpoint=checkpoint, deadline=deadline)
    if (archive_path.is_symlink() or not archive_path.is_file()
            or not 0 < archive_path.stat().st_size <= MAX_ARCHIVE_BYTES):
        raise ValueError('worker_source_archive_budget')
    with archive_path.open('rb') as handle:
        archive_hash = hashlib.file_digest(handle, 'sha256').hexdigest()
    prefix = name.rsplit('/', 1)[1] + '-' + revision
    seen, materialized = set(), set()
    files = 0

    class ExpandedReader:
        def __init__(self, stream):
            self.stream, self.count = stream, 0

        def read(self, size):
            checkpoint()
            if time.monotonic() >= deadline:
                raise ValueError('worker_source_deadline')
            raw = self.stream.read(min(size, 65536))
            self.count += len(raw)
            if self.count > MAX_ARCHIVE_EXPANDED_BYTES:
                raise ValueError('worker_source_archive_expansion_budget')
            checkpoint()
            return raw

    try:
        with gzip.open(archive_path, 'rb') as compressed:
            reader = ExpandedReader(compressed)
            with tarfile.open(fileobj=reader, mode='r|', bufsize=65536) as archive:
                for member in archive:
                    checkpoint()
                    if time.monotonic() >= deadline:
                        raise ValueError('worker_source_deadline')
                    path = member.name.rstrip('/') if member.isdir() else member.name
                    if path in seen or len(seen) > len(entries):
                        raise ValueError('worker_source_archive_population_invalid')
                    seen.add(path)
                    if path == prefix:
                        if not member.isdir():
                            raise ValueError('worker_source_archive_root_invalid')
                        continue
                    if not path.startswith(prefix + '/'):
                        raise ValueError('worker_source_archive_path_invalid')
                    path = path[len(prefix) + 1:]
                    if (not path or len(path) > 1000 or path.startswith('/') or ':' in path or '\\' in path
                            or PurePosixPath(path).as_posix() != path
                            or any(part in {'.', '..', '.git'} for part in path.split('/'))
                            or any(ord(char) < 32 or ord(char) == 127 for char in path)):
                        raise ValueError('worker_source_archive_path_invalid')
                    entry = entries.get(path, {})
                    if member.isdir():
                        if entry.get('type') not in {'tree', 'commit'}:
                            raise ValueError('worker_source_archive_population_invalid')
                        continue
                    # Git symlinks may be present outside the selected population.
                    # Verify their stored link text but never create a filesystem link.
                    if member.issym() and path not in population and entry.get('mode') == '120000':
                        raw = member.linkname.encode('utf-8')
                        digest = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw,
                                              usedforsecurity=False).hexdigest()
                        if len(raw) != entry.get('size') or digest != entry.get('sha'):
                            raise ValueError('worker_source_digest_mismatch')
                        continue
                    if (member.type not in {tarfile.REGTYPE, tarfile.AREGTYPE} or member.sparse is not None
                            or entry.get('type') != 'blob' or entry.get('mode') not in {'100644', '100755'}
                            or type(entry.get('size')) is not int
                            or (path in originals and not 0 <= member.size <= MAX_BYTES)
                            or (path not in originals and member.size != entry['size'])):
                        raise ValueError('worker_source_archive_type_or_size_invalid')
                    selected = path in population
                    output = inputs / path if selected else None
                    if output is not None:
                        output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    blob = hashlib.sha1(b'blob ' + str(member.size).encode() + b'\0', usedforsecurity=False)
                    sha256 = hashlib.sha256()
                    count = 0
                    handle = output.open('xb') if output is not None else None
                    try:
                        with archive.extractfile(member) as content:
                            while True:
                                checkpoint()
                                if time.monotonic() >= deadline:
                                    raise ValueError('worker_source_deadline')
                                raw = content.read(65536)
                                if not raw:
                                    break
                                if selected and path not in originals and count == 0 and raw.startswith(b'version https://git-lfs.github.com/spec/v1'):
                                    raise ValueError('worker_source_type_unsupported')
                                count += len(raw)
                                if count > member.size:
                                    raise ValueError('worker_source_archive_type_or_size_invalid')
                                blob.update(raw); sha256.update(raw)
                                if handle is not None and path not in originals:
                                    handle.write(raw)
                        if path in originals:
                            original = originals[path]
                            if selected and original.startswith(b'version https://git-lfs.github.com/spec/v1'):
                                raise ValueError('worker_source_type_unsupported')
                            if handle is not None:
                                handle.write(original)
                    finally:
                        if handle is not None:
                            handle.close()
                    digest256 = hashlib.sha256(originals[path]).hexdigest() if path in originals else sha256.hexdigest()
                    expected256 = population.get(path) if selected else None
                    if (count != member.size or (path not in originals and blob.hexdigest() != entry.get('sha'))
                            or (selected and expected256 is not None and digest256 != expected256)):
                        raise ValueError('worker_source_digest_mismatch')
                    if selected and expected256 is None:
                        population[path] = digest256
                    files += 1
                    if selected:
                        output.chmod(0o555 if entry['mode'] == '100755' else 0o444)
                        materialized.add(path)
                # Consume all buffered and remaining padding, reaching gzip EOF
                # so a truncated trailer, concatenated tar or expansion bomb fails.
                while True:
                    trailing = archive.fileobj.read(65536)
                    if not trailing:
                        break
                    if any(trailing):
                        raise ValueError('worker_source_archive_trailing_data')
            if materialized != set(population):
                raise ValueError('worker_source_archive_population_incomplete')
    except (tarfile.TarError, OSError, EOFError, UnicodeError):
        raise ValueError('worker_source_archive_invalid') from None
    return {'kind': 'github_exact_commit_tar', 'archive_sha256': archive_hash,
        'compressed_bytes': archive_path.stat().st_size, 'expanded_bytes': reader.count,
        'archive_files': files, 'selected_files': len(materialized), 'network_requests': 3 + extra_requests,
        **({'exact_blob_overrides': sorted(originals)} if originals else {})}


def acquire_public_github_inputs(job, root, checkpoint, *, download=download_public):
    identity = job['identity']
    repository = identity['repository_id']
    parsed = urlsplit(repository)
    path_match = re.fullmatch(r'/([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?', parsed.path)
    short_match = re.fullmatch(r'([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?', repository)
    if (parsed.scheme == 'https' and parsed.netloc == 'github.com' and path_match
            and not parsed.query and not parsed.fragment):
        owner, project = path_match.group(1), path_match.group(2)
    elif not parsed.scheme and not parsed.netloc and short_match:
        owner, project = short_match.group(1), short_match.group(2)
    else:
        owner = project = ''
    revision = identity['revision']
    if (not owner or not project or project in {'.', '..'}
            or not re.fullmatch(r'[0-9a-f]{40}', revision)
            or job.get('source_access') != {'mode': 'anonymous_public', 'credential_used': False}
            or job['source_access']['credential_used'] is not False):
        raise ValueError('worker_source_repository_unsupported')
    contract = job['contract']
    maximum = MAX_BYTES
    profile = contract.get('profile')
    if profile in {'cpp-full-project-v1', 'cpp-configure-first-v2'}:
        from nico.assessment_worker_receipts import validate_contract
        contract = validate_contract(contract)
        maximum = contract['configuration']['source_byte_limit']
    derive_population = profile == 'cpp-configure-first-v2'
    population = dict(contract['targets'])
    if (not derive_population and not 1 <= len(population) <= 20000) or len(population) > 20000:
        raise ValueError('worker_source_population_invalid')
    for path, digest in population.items():
        if (not isinstance(path, str) or not path or len(path) > 1000
                or path.startswith('/') or ':' in path or '\\' in path
                or PurePosixPath(path).as_posix() != path
                or any(part in {'.', '..', '.git'} for part in path.split('/'))
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            raise ValueError('worker_source_population_invalid')
    root = Path(root).resolve(strict=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o022:
        raise ValueError('worker_source_destination_invalid')
    destination = root / 'source'
    if destination.exists() or destination.is_symlink():
        raise ValueError('worker_source_destination_exists')
    deadline = time.monotonic() + min(300, max(0, job['deadline_epoch'] - time.time()))
    name = owner + '/' + project
    api = 'https://api.github.com/repos/' + name + '/git/'
    requester_id = requester_source_repository_id(identity)
    if requester_id is not None:
        api = f"https://api.github.com/repositories/{requester_id}/git/"
    checkpoint()
    with tempfile.TemporaryDirectory(prefix='.nico-source-', dir=root) as temporary:
        stage = Path(temporary)
        def metadata(url, filename, limit):
            output = stage / filename
            download(url, output, limit=limit, checkpoint=checkpoint, deadline=deadline)
            value = json.loads(output.read_bytes(), object_pairs_hook=_unique_object)
            if not isinstance(value, dict):
                raise ValueError('worker_source_metadata_invalid')
            return value
        def verify_requester_repository(filename):
            repo = metadata(f"https://api.github.com/repositories/{requester_id}", filename, 1024 * 1024)
            if (type(repo.get("id")) is not int or repo["id"] != requester_id or repo.get("full_name") != name
                    or repo.get("private") is not False or repo.get("visibility") != "public"):
                raise ValueError("worker_requester_repository_mismatch")
        if requester_id is not None:
            verify_requester_repository("repository.json")
        commit = metadata(api + 'commits/' + revision, 'commit.json', 1024 * 1024)
        tree_sha = (commit.get('tree') or {}).get('sha', '')
        if commit.get('sha') != revision or not re.fullmatch(r'[0-9a-f]{40}', tree_sha):
            raise ValueError('worker_source_revision_mismatch')
        tree = metadata(api + 'trees/' + tree_sha + '?recursive=1', 'tree.json', 8 * 1024 * 1024)
        if tree.get('sha') != tree_sha or tree.get('truncated') is not False or not isinstance(tree.get('tree'), list):
            raise ValueError('worker_source_tree_incomplete')
        entries = {}
        for entry in tree['tree']:
            path = entry.get('path') if isinstance(entry, dict) else None
            if (not isinstance(path, str) or not path or len(path) > 1000
                    or path.startswith('/') or ':' in path or '\\' in path
                    or PurePosixPath(path).as_posix() != path
                    or any(part in {'.', '..', '.git'} for part in path.split('/'))
                    or any(ord(c) < 32 or ord(c) == 127 for c in path) or path in entries):
                raise ValueError('worker_source_tree_invalid')
            entries[path] = entry
        excluded = []
        if derive_population:
            if tree_sha != contract['configuration']['expected_tree_sha']:
                raise ValueError('worker_source_tree_identity_mismatch')
            for path, entry in sorted(entries.items()):
                mode, kind, size = entry.get('mode'), entry.get('type'), entry.get('size')
                if kind == 'blob' and mode in {'100644', '100755'}:
                    if type(size) is not int or not 0 <= size <= maximum:
                        raise ValueError('worker_source_type_or_size_invalid')
                    population[path] = None
                elif kind == 'blob' and mode == '120000':
                    excluded.append({'path': path, 'reason': 'unmaterialized_symlink'})
                    if Path(path).suffix.lower() in {'.c','.cc','.cpp','.cxx','.h','.hh','.hpp','.hxx'}:
                        raise ValueError('worker_source_required_source_symlink')
                elif kind == 'commit' and mode == '160000':
                    excluded.append({'path': path, 'reason': 'unmaterialized_gitlink'})
            if not population or len(population) > 20000:
                raise ValueError('worker_source_population_invalid')
        total = 0
        for path in population:
            entry = entries.get(path, {})
            size = entry.get('size')
            if (entry.get('mode') not in {'100644', '100755'} or entry.get('type') != 'blob'
                    or not re.fullmatch(r'[0-9a-f]{40}', entry.get('sha', ''))
                    or type(size) is not int or not 0 <= size <= MAX_BYTES):
                raise ValueError('worker_source_type_or_size_invalid')
            total += size
        if total > maximum:
            raise ValueError('worker_source_budget_exceeded')
        inputs = stage / 'inputs'
        inputs.mkdir(mode=0o700)
        transport = None
        use_archive = (profile in {'cpp-full-project-v1', 'cpp-configure-first-v2'}
            and len(population) >= ARCHIVE_MINIMUM_POPULATION and _archive_fits(entries, maximum))
        if use_archive:
            # Codeload only accepts names. Verify the returned bytes against the numeric
            # tree and bracket transport with identity checks before releasing the workspace.
            transport = _materialize_archive(name, revision, stage, entries, population, inputs,
                                             checkpoint, deadline, download, blob_api=api if requester_id else None)
            if requester_id is not None:
                verify_requester_repository("repository-after.json")
                current = metadata(api + 'commits/' + revision, 'commit-after.json', 1024 * 1024)
                if current.get("sha") != revision or (current.get("tree") or {}).get("sha") != tree_sha:
                    raise ValueError("worker_source_revision_mismatch")
                transport["network_requests"] += 3
        else:
            verified_blobs = {}
            for path, digest in sorted(population.items()):
                checkpoint()
                entry = entries[path]
                output = inputs / path
                output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if requester_id is not None and entry['sha'] in verified_blobs:
                    shutil.copyfile(verified_blobs[entry['sha']], output)
                else:
                    url = (api + 'blobs/' + entry['sha'] if requester_id is not None else
                           'https://raw.githubusercontent.com/' + name + '/' + revision + '/' + quote(path, safe='/'))
                    download(url, output, limit=max(1, entry['size']), checkpoint=checkpoint, deadline=deadline)
                raw = output.read_bytes()
                oid = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw, usedforsecurity=False).hexdigest()
                digest256 = hashlib.sha256(raw).hexdigest()
                if (len(raw) != entry['size'] or oid != entry['sha']
                        or (digest is not None and digest256 != digest)):
                    raise ValueError('worker_source_digest_mismatch')
                if requester_id is not None:
                    verified_blobs[oid] = output
                if digest is None:
                    population[path] = digest256
                if raw.startswith(b'version https://git-lfs.github.com/spec/v1'):
                    raise ValueError('worker_source_type_unsupported')
                output.chmod(0o555 if profile in {'cpp-full-project-v1','cpp-configure-first-v2'} and entry['mode'] == '100755' else 0o444)
        checkpoint()
        if time.monotonic() >= deadline:
            raise ValueError('worker_source_deadline')
        destination.mkdir(mode=0o700)
        os.replace(inputs, destination)
    return destination, {'schema': ('nico.github_https_tree_materialization.v2' if derive_population
            else 'nico.github_https_input_materialization.v1'),
        'commit_sha': revision, 'tree_sha': tree_sha, 'inputs': population,
        'population_sha256': hashlib.sha256(json.dumps(population, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
        'required_count': len(population), 'materialized_count': len(population), 'source_bytes': total,
        'analyzed_count': None, 'authorized': False, 'assessed_code_executed': False,
        **({'freeze_point': 'after_materialization_before_configuration', 'excluded_entries': excluded} if derive_population else {}),
        **({'requester_repository_id': requester_id,
            'requester_source_transport': 'verified_archive' if use_archive else 'repository_id_blobs'}
           if requester_id is not None else {}),
        **({'transport': transport} if transport is not None else {})}
