"""Original-byte planning evidence; no assessed code or remote source runs."""
import base64
from copy import deepcopy
import hashlib
import io
import json
import subprocess
from urllib.parse import unquote
import zipfile

import pytest

from nico import snapshot_repository_evidence as snapshot
from nico import full_source_archive_profile_v1 as archive
from test_snapshot_repository_evidence import FakeSnapshotClient, _context, _snapshot
from test_source_architecture_profile_evidence import Store

RAW = b'// original byte: \xff\nint value() { return 7; }\n'


def blob(raw):
    return hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw, usedforsecurity=False).hexdigest()


class RawClient(FakeSnapshotClient):
    def __init__(self, *, wrong_blob=False, **kwargs):
        super().__init__(**kwargs)
        self.files = {'source.cpp': RAW}
        self.wrong_blob = wrong_blob

    def get_json(self, url, params=None):
        self.calls.append((url, params))
        suffix = url.split('/repos/BoneManTGRM/NICO', 1)[-1]
        if suffix.startswith('/git/trees/'):
            return {'sha': self.tree_sha, 'truncated': self.tree_truncated, 'tree': [
                {'type': 'blob', 'mode': '100644', 'path': path, 'size': len(raw),
                 'sha': 'c' * 40 if self.wrong_blob else blob(raw)}
                for path, raw in self.files.items()]}, None
        if suffix == '/contents':
            return [{'name': path} for path in self.files], None
        if suffix.startswith('/contents/'):
            raw = self.files[unquote(suffix.removeprefix('/contents/'))]
            return {'type': 'file', 'size': len(raw), 'content': base64.b64encode(raw).decode()}, None
        return super().get_json(url, params)


def collect(monkeypatch, client):
    profile = snapshot._profile
    while hasattr(profile, '__wrapped__'):
        profile = profile.__wrapped__
    monkeypatch.setattr(snapshot, '_profile', profile)
    context = _context()
    captured = _snapshot(context)
    store = Store()
    repository, _ = snapshot.collect_snapshot_repository_evidence(context, captured, client=client, store=store)
    return repository['execution_input_manifest'], repository, store


def test_collector_persists_original_bytes_not_reencoded_report_text(monkeypatch):
    manifest, repository, store = collect(monkeypatch, RawClient())
    row = manifest['members']['source.cpp']
    assert row == {'blob_sha': blob(RAW), 'sha256': hashlib.sha256(RAW).hexdigest(), 'bytes': len(RAW)}
    assert row['sha256'] != hashlib.sha256(RAW.decode('utf-8', errors='replace').encode()).hexdigest()
    assert manifest['snapshot_commit_sha'] == 'a' * 40 and manifest['snapshot_tree_sha'] == 'b' * 40
    assert manifest['selected_population_verified'] is True
    assert manifest['assessment_contract_selected'] is False
    assert manifest['selected_paths'] == ['source.cpp'] and manifest['unverified_paths'] == []
    retained = store.data[('evidence_items', repository['evidence_id'])]
    assert retained['filename'] == 'snapshot-repository-evidence.json'
    assert retained['evidence']['execution_input_manifest'] == manifest
    assert repository['file_evidence']['files_profiled'] == 1
    unsigned = deepcopy(manifest); digest = unsigned.pop('manifest_sha256')
    assert hashlib.sha256(json.dumps(unsigned, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == digest


def test_blob_substitution_cannot_produce_execution_identity(monkeypatch):
    manifest, _, _ = collect(monkeypatch, RawClient(wrong_blob=True))
    assert manifest['members'] == {}
    assert manifest['unverified_paths'] == ['source.cpp']
    assert manifest['selected_population_verified'] is False


def test_truncated_inventory_is_not_promoted_by_successful_file_reads(monkeypatch):
    manifest, _, _ = collect(monkeypatch, RawClient(tree_truncated=True))
    assert manifest['inventory_complete'] is False and manifest['selected_population_verified'] is False


@pytest.mark.parametrize('change', ['missing_raw', 'missing_tree', 'wrong_tree', 'missing_file', 'extended_text'])
def test_incomplete_or_report_only_profile_cannot_supply_execution_contract(change):
    from nico.snapshot_execution_inputs import execution_input_manifest
    profile = {'files': {'source.cpp': RAW.decode('utf-8', errors='replace')},
        'raw_input_records': {'source.cpp': {'blob_sha': blob(RAW), 'sha256': hashlib.sha256(RAW).hexdigest(), 'bytes': len(RAW)}},
        'raw_input_selected_paths': ['source.cpp'], 'tree_paths': ['source.cpp'],
        'tree_sha': 'b' * 40, 'tree_collection_succeeded': True, 'tree_truncated': False}
    if change == 'missing_raw': profile.pop('raw_input_records')
    elif change == 'missing_tree': profile.pop('tree_sha')
    elif change == 'wrong_tree': profile['tree_sha'] = 'c' * 40
    elif change == 'missing_file': profile['raw_input_selected_paths'].append('missing.h')
    else: profile['files']['additional.cpp'] = 'int other;'
    manifest = execution_input_manifest(profile, {'commit_sha': 'a' * 40, 'tree_sha': 'b' * 40})
    assert manifest['selected_population_verified'] is False
    assert manifest['assessment_contract_selected'] is False


def test_archive_capture_keeps_original_hashes_but_requires_matching_tree(monkeypatch):
    source = io.BytesIO()
    with zipfile.ZipFile(source, 'w') as z:
        z.writestr('root/source.cpp', RAW)
    files, metadata = archive._archive_sources(source.getvalue())
    assert metadata['source_raw_input_records']['source.cpp']['sha256'] == hashlib.sha256(RAW).hexdigest()
    base = snapshot._profile
    while hasattr(base, '__wrapped__'): base = base.__wrapped__
    monkeypatch.setattr(snapshot, '_profile', base)
    archive.install_full_source_archive_profile_v1()
    monkeypatch.setattr(archive, '_download_archive', lambda *a: source.getvalue())
    from nico.snapshot_execution_inputs import execution_input_manifest
    for wrong in (False, True):
        profile = snapshot._profile(RawClient(wrong_blob=wrong), 'BoneManTGRM/NICO',
                                    {'commit_sha': 'a' * 40, 'tree_sha': 'b' * 40})
        manifest = execution_input_manifest(profile, {'commit_sha': 'a' * 40, 'tree_sha': 'b' * 40})
        assert manifest['selected_population_verified'] is (not wrong)
        assert bool(manifest['members']) is (not wrong)
        assert profile['files'] == files  # report decoding remains a separate representation


def test_real_owned_git_profile_preserves_raw_identity(monkeypatch, tmp_path):
    origin = tmp_path / 'owned'; origin.mkdir()
    def git(*args):
        return subprocess.run(['git', *args], cwd=origin, check=True, capture_output=True, text=True).stdout.strip()
    git('init'); (origin / 'source.cpp').write_bytes(RAW); git('add', '.')
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'owned bytes')
    sha, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    monkeypatch.setattr(snapshot.snapshot_capture, '_configure_public_origin',
        lambda path, url: subprocess.run(['git', 'remote', 'add', 'origin', str(origin)], cwd=path, check=True))
    monkeypatch.setattr(snapshot.snapshot_capture, '_git_fetch_exact_sha',
        lambda path, revision, env, runner: subprocess.run(['git', 'fetch', '--depth=1', 'origin', revision],
                                                          cwd=path, capture_output=True, text=True))
    profile, error = snapshot._public_git_profile('owned/control', sha, tree)
    assert not error
    from nico.snapshot_execution_inputs import execution_input_manifest
    manifest = execution_input_manifest(profile, {'commit_sha': sha, 'tree_sha': tree})
    assert manifest['selected_population_verified'] is True
    assert manifest['members']['source.cpp']['sha256'] == hashlib.sha256(RAW).hexdigest()


def _bounded_fallback(monkeypatch, client, archive_files=None):
    from nico.assessment_network_budget import _bounded_snapshot_profile

    context = dict(_context(), provider_access_mode='anonymous_public', provider_credential_used=False)
    captured = dict(_snapshot(context), provider='github', provider_instance='github.com',
                    repository_visibility='public', provider_access_observed=True,
                    access_mode='anonymous_public', credential_used=False, exact_commit_verified=True)
    monkeypatch.setattr(snapshot, '_public_git_profile', lambda *_: (None, 'git_unavailable'))
    monkeypatch.setattr(snapshot, '_profile', _bounded_snapshot_profile)
    if archive_files is not None:
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as output:
            for name, content in archive_files.items():
                output.writestr('root/' + name, content)
        archive.install_full_source_archive_profile_v1()
        monkeypatch.setattr(archive, '_download_archive', lambda *_: stream.getvalue())
    store = Store()
    repository, _ = snapshot.collect_snapshot_repository_evidence(context, captured, client=client, store=store)
    return context, captured, repository, store


@pytest.mark.parametrize('sources', [('main.c',), ('main.cpp',), ('main.cpp', 'helper.c')])
def test_bounded_fallback_retains_exact_native_sources_without_an_archive(monkeypatch, sources):
    client = RawClient()
    client.files = {'CMakeLists.txt': b'project(control)\n', **{name: RAW for name in sources}}
    _, captured, repository, _ = _bounded_fallback(monkeypatch, client)
    manifest = repository['execution_input_manifest']
    assert manifest['selected_paths'] == manifest['inventory_paths'] == sorted(client.files)
    assert manifest['selected_population_verified'] is True
    assert manifest['snapshot_tree_sha'] == captured['tree_sha']
    for name, content in client.files.items():
        assert manifest['members'][name]['sha256'] == hashlib.sha256(content).hexdigest()
        assert (client.repo_url(captured['repository'], '/contents/' + name),
                {'ref': captured['commit_sha']}) in client.calls


@pytest.mark.parametrize('mutation', ['missing_truncated', 'numeric_truncated', 'duplicate',
                                      'wrong_tree', 'missing_tree', 'archive_only'])
def test_bounded_fallback_does_not_promote_an_unconfirmed_inventory(monkeypatch, mutation):
    client = RawClient()
    client.files = {'CMakeLists.txt': b'project(control)\n', 'main.c': RAW}
    original = client.get_json

    def changed(url, params=None):
        response, error = original(url, params)
        if '/git/trees/' in url:
            if mutation == 'missing_truncated':
                response.pop('truncated')
            elif mutation == 'numeric_truncated':
                response['truncated'] = 0
            elif mutation == 'duplicate':
                response['tree'].append(response['tree'][0])
            elif mutation == 'wrong_tree':
                response['sha'] = 'd' * 40
            elif mutation == 'missing_tree':
                response.pop('sha')
        return response, error

    client.get_json = changed
    files = {'main.cpp': RAW} if mutation == 'archive_only' else None
    _, captured, repository, _ = _bounded_fallback(monkeypatch, client, files)
    assert repository['snapshot_tree_sha'] == captured['tree_sha']
    if mutation in ('wrong_tree', 'missing_tree'):
        assert not repository['provider_source_fingerprint']
    assert repository['required_source_evidence_complete'] is False
    assert repository['execution_input_manifest']['inventory_complete'] is False
    assert repository['file_evidence']['profile_coverage']['inventory_complete'] is False


@pytest.mark.parametrize('mismatch', ['commit_sha', 'tree_sha', 'run_id', 'context_commit'])
def test_cached_evidence_never_crosses_a_changed_snapshot(monkeypatch, mismatch):
    client = RawClient()
    context, captured, _, store = _bounded_fallback(monkeypatch, client)
    before = list(client.calls)
    if mismatch == 'context_commit':
        context['commit_sha'] = 'd' * 40
    else:
        captured[mismatch] = 'd' * 40
    repository, complexity = snapshot.collect_snapshot_repository_evidence(
        context, captured, client=client, store=store)
    assert repository['status'] == complexity['status'] == 'unavailable'
    assert 'execution_input_manifest' not in repository
    assert client.calls == before


@pytest.mark.parametrize('change', ['partial_repository', 'partial_complexity', 'access'])
def test_mismatched_cache_cannot_replace_or_reuse_evidence(monkeypatch, change):
    client = RawClient()
    context, captured, previous, store = _bounded_fallback(monkeypatch, client)
    if change == 'access':
        captured.update(access_mode='authenticated_read_only', credential_used=True)
    else:
        for key in list(store.data):
            is_repository = key[1] == previous['evidence_id']
            if is_repository == (change == 'partial_complexity'):
                del store.data[key]
        captured['commit_sha'] = 'e' * 40
    before = deepcopy(store.data)
    client.calls.clear()
    repository, complexity = snapshot.collect_snapshot_repository_evidence(
        context, captured, client=client, store=store)
    assert repository['status'] == complexity['status'] == 'unavailable'
    assert not client.calls and store.data == before


def test_mismatched_content_cannot_be_complete_required_source(monkeypatch):
    client = RawClient(wrong_blob=True)
    _, _, repository, _ = _bounded_fallback(monkeypatch, client)
    assert repository['required_source_evidence_complete'] is False
    assert repository['execution_input_manifest']['unverified_paths'] == ['source.cpp']


def test_archive_substitution_keeps_the_verified_original(monkeypatch):
    client = RawClient()
    _, _, repository, _ = _bounded_fallback(monkeypatch, client, {'source.cpp': b'// archive expansion\n'})
    manifest = repository['execution_input_manifest']
    assert manifest['members']['source.cpp']['sha256'] == hashlib.sha256(RAW).hexdigest()
    assert manifest['selected_population_verified'] is True
    assert repository['required_source_evidence_complete'] is True


@pytest.mark.parametrize("variant", ["c-only", "cpp-only", "mixed"])
def test_owned_git_inventory_reaches_requester_selection(monkeypatch, tmp_path, variant):
    """Local Git object reads only. Never provision, dispatch, build or run these sources."""
    from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE, select_configure_first_contract
    from scripts.owned_requester_cpp_source import FIXTURES, IMAGE_CONFIG, owned_source
    from tests.cpp_release_fixture import retrieval_settings
    from tests.test_cpp_production_selection import env, RELEASE

    exact = FIXTURES[variant]
    _, _, names = owned_source(tmp_path, IMAGE_CONFIG, variant=variant)
    origin = tmp_path / "owned-cmake-objects.git"
    monkeypatch.setattr(snapshot.snapshot_capture, "_configure_public_origin",
                        lambda path, url: subprocess.run(["git", "remote", "add", "origin", str(origin)],
                                                          cwd=path, check=True))
    monkeypatch.setattr(snapshot.snapshot_capture, "_git_fetch_exact_sha",
                        lambda path, revision, env, runner: subprocess.run(
                            ["git", "fetch", "--depth=1", "origin", revision], cwd=path, capture_output=True))
    context = dict(_context(), provider_access_mode='anonymous_public', provider_credential_used=False)
    captured = dict(_snapshot(context), provider='github', repository_visibility='public',
                    provider_access_observed=True, access_mode='anonymous_public', credential_used=False,
                    exact_commit_verified=True, commit_sha=exact.commit, tree_sha=exact.tree)
    monkeypatch.setattr(snapshot, "_profile", lambda *_: pytest.fail("unexpected API fallback"))
    repository, _ = snapshot.collect_snapshot_repository_evidence(context, captured, client=RawClient(), store=Store())
    assert repository["required_source_acquisition"] == "credential_free_exact_sha_git"
    manifest = repository["execution_input_manifest"]
    assert manifest["snapshot_commit_sha"] == exact.commit and manifest["inventory_paths"] == names
    assert manifest["snapshot_tree_sha"] == exact.tree and manifest["selected_population_verified"] is True
    settings = {**env(), "NICO_CPP_CONFIGURE_FIRST_ENABLED": REQUESTER_CTEST_MODE}
    step = dict(status="complete", repository_snapshot=captured, repository_evidence=repository)
    contract = select_configure_first_contract(step, environ=settings | retrieval_settings(settings),
                                               release_revision=RELEASE, requester_run=True,
                                               authorize_requester=lambda value: value == captured)
    assert contract["configuration"]["expected_tree_sha"] == exact.tree


def test_bounded_fallback_preserves_ordinary_priority_and_file_limit(monkeypatch):
    client = RawClient()
    monkeypatch.setattr(snapshot, "MAX_TEXT_FILES", 2)
    client.files = {"first.c": RAW, "app.py": b"value = 1", "README.md": b"Read me"}
    _, _, repository, _ = _bounded_fallback(monkeypatch, client)
    manifest = repository["execution_input_manifest"]
    assert manifest["inventory_paths"] == sorted(client.files)
    assert manifest["selected_paths"] == ["README.md", "app.py"]
    assert not any(url.endswith("/first.c") for url, _ in client.calls)
