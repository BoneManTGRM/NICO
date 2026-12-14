"""A completed qualification never grants a registry write."""
from pathlib import Path
import hashlib
import json
import zipfile

import pytest
import yaml

from scripts import cpp_full_project_release as release
from scripts import cpp_publication_gate as gate
from tests.test_cpp_full_project_release import trusted

BASE = Path('.github/workflows')
QUALIFY = 'cpp-full-project-release.yml'
PUBLISH = 'cpp-full-project-publication.yml'


def workflow(name):
    return yaml.load((BASE / name).read_text(), Loader=yaml.BaseLoader)


def test_qualification_has_no_automatic_or_registry_authority():
    workflow_data = workflow(QUALIFY)
    assert set(workflow_data['jobs']) == {'qualify-image'}
    assert set(workflow_data['on']) == {'workflow_dispatch'}
    assert workflow_data['permissions'] == {'contents': 'read'}
    raw = (BASE / QUALIFY).read_text()
    for forbidden in ('packages:', 'NICO_IMAGE_PUBLICATION_TOKEN', 'docker push', 'NICO_IMAGE_RELEASE_MODE'):
        assert forbidden not in raw


def test_old_marked_push_cannot_enter_publication(trusted, tmp_path, monkeypatch):
    event = tmp_path / 'event'
    event.write_text(json.dumps({'head_commit': {'message': '[cpp-qualify]'}}))
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')


def test_receipt_needs_separate_run_and_release_tree(trusted, monkeypatch):
    monkeypatch.setenv('GITHUB_RUN_ID', '123')
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'f'*64)
    monkeypatch.delenv('NICO_IMAGE_QUALIFICATION_RUN_ID', raising=False)
    monkeypatch.delenv('NICO_IMAGE_SOURCE_TREE_SHA', raising=False)
    with pytest.raises(ValueError, match='identity'):
        release._qualification()


def test_owned_controls_cannot_acquire_a_benchmark_or_export_an_image():
    data = workflow(QUALIFY)
    assert data['on']['workflow_dispatch']['inputs']['scope']['default'] == 'owned-controls'
    qualify = data['jobs']['qualify-image']
    steps = qualify['steps']
    assert 'qualification/owned-requester-evidence' in qualify['if']
    assert 'owned-controls' in qualify['if']
    assert 'expected_sha' not in qualify['if']  # Moved heads must fail the checkout check, never skip it.
    assert 'scripts/cpp_publication_gate.py qualify-image' in steps[1]['run']
    full = [step for step in steps if step.get('if') == "inputs.scope == 'full-benchmark'"]
    owned = json.dumps([step for step in steps if step not in full])
    assert all(name in owned for name in ('qualify_cppcheck_worker_control',
        'qualify_cpp_worker_container', 'qualify_cpp_full_project_integration',
        'qualify_cpp_project_generated_context', 'docker build --network=none'))
    for token in ('bitcoin/bitcoin', 'bb5296576e8f1a9fc11c19d9a25ba02ed4547e24',
                  'bitcoin-core/qa-assets', 'b33d85102d169b54d966ea315ad81a636680aefa',
                  'cd789a58ec45916e1721cdd14e82ca4c93100959f1cef4e229b22e3bf539f095',
                  'qualify_cpp_project_configuration', '--accept-completed-collection',
                  'cpp_full_project_handoff', 'full-project-image-handoff', 'handoff-upload'):
        assert token not in owned and token in json.dumps(full)


def test_only_separate_approved_main_dispatch_can_write():
    data = workflow(PUBLISH)
    assert set(data['on']) == {'workflow_dispatch'}
    assert all(item['required'] == 'true' for item in data['on']['workflow_dispatch']['inputs'].values())
    verify, publish = (data['jobs'][key] for key in ('verify-qualification', 'publish-image'))
    pull = workflow('cpp-full-project-retrieval.yml')['jobs']['verify-image']
    assert "github.ref == 'refs/heads/main'" in verify['if'] and 'github.run_attempt == 1' in verify['if']
    assert 'expected_sha' not in verify['if']
    assert verify['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert 'cpp_publication_gate.py verify-qualification' in verify['steps'][-1]['run']
    assert publish['needs'] == 'verify-qualification' and 'needs' not in pull
    assert pull['permissions']['packages'] == 'read'
    assert sum(j['permissions'].get('packages') == 'write' for j in data['jobs'].values()) == 1
    sequence = json.dumps(publish['steps'])
    assert (sequence.index('cpp_publication_gate.py publish-image') < sequence.index('/zip')
            < sequence.index('cpp_publication_gate.py extract') < sequence.index('cpp-image-publication-intent-')
            < sequence.index('NICO_IMAGE_PUBLICATION_TOKEN') < sequence.index('sha256sum image-publication'))
    assert 'DockerRootDir' in json.dumps(pull['steps'])



@pytest.fixture
def approved(trusted, monkeypatch):
    monkeypatch.setenv('GITHUB_JOB', 'verify-qualification')
    monkeypatch.setenv('GITHUB_RUN_ID', '7891')
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'c'*64)
    monkeypatch.setattr(gate.subprocess, 'check_output', lambda *a, **kw: 'a'*40+' '+'7'*40)
    monkeypatch.setattr(gate.subprocess, 'run', lambda *a, **kw: None)
    repo = dict(id=gate.REPO_ID, full_name=gate.REPO)
    run = dict(id=456, path=gate.QUALIFICATION, event='workflow_dispatch', head_sha='a'*40,
               head_branch='main', run_attempt=1, status='completed', conclusion='success',
               repository=repo, head_repository=repo)
    artifact = dict(id=789, name='full-project-image-handoff-'+'a'*40+'-456-1', size_in_bytes=100,
                    expired=False, digest='sha256:'+'c'*64,
                    workflow_run=dict(id=456, head_sha='a'*40, head_branch='main',
                                      repository_id=gate.REPO_ID, head_repository_id=gate.REPO_ID))
    return {'actions/runs/456': run, 'actions/artifacts/789': artifact,
            'actions/artifacts?name=cpp-image-publication-intent-'+'b'*64: dict(total_count=0, artifacts=[])}


@pytest.mark.parametrize('which,key,change', [
    (0, 'path', 'cpp-worker-boundary-qualification.yml'), (0, 'event', 'push'), (0, 'id', 777),
    (0, 'run_attempt', 2), (0, 'conclusion', 'failure'), (0, 'status', 'in_progress'),
    (0, 'head_branch', 'other'), (0, 'head_sha', 'b'*40), (0, 'head_repository', {}),
    (1, 'id', 778), (1, 'name', 'cpp-owned-controls-evidence'), (1, 'expired', True),
    (1, 'digest', 'sha256:'+'e'*64), (1, 'size_in_bytes', 0), (1, 'workflow_run', {}),
    (2, 'total_count', 1), (2, 'artifacts', [{}]),
])
def test_mismatched_actions_records_stop_before_registry_access(approved, which, key, change):
    list(approved.values())[which][key] = change
    with pytest.raises(ValueError):
        gate.confirm_qualification(approved.__getitem__)


def test_verified_run_and_artifact_agree(approved):
    gate.confirm_qualification(approved.__getitem__)
    from nico.assessment_cpp_release_binding import QUALIFICATION_WORKFLOW
    pins = gate.publication_pins()
    assert pins['workflow_ref'] == release.WORKFLOW
    assert pins['qualification_workflow_ref'] == QUALIFICATION_WORKFLOW


@pytest.mark.parametrize('key,change', [
    ('GITHUB_SHA', 'e'*40), ('GITHUB_WORKFLOW_REF', gate.QUALIFICATION),
    ('NICO_IMAGE_SOURCE_TREE_SHA', 'f'*40), ('NICO_IMAGE_SOURCE_SHA', 'f'*40),
    ('NICO_IMAGE_QUALIFICATION_RUN_ID', '7891'), ('NICO_IMAGE_QUALIFICATION_ARTIFACT_ID', '0'),
    ('GITHUB_JOB', 'publish-image'), ('GITHUB_RUN_ATTEMPT', '2'),
])
def test_unapproved_context_never_requests_a_download(approved, monkeypatch, key, change):
    monkeypatch.setenv(key, change)
    with pytest.raises(ValueError):
        gate.confirm_qualification(lambda path: pytest.fail('unexpected API call'))


@pytest.mark.parametrize('ref,scope,allowed', [
    (gate.OWNED, 'owned-controls', True), (gate.OWNED, 'full-benchmark', False),
    (gate.MAIN, 'full-benchmark', True), (gate.MAIN, 'owned-controls', True),
    (gate.MAIN, 'unspecified', False),
])
def test_source_bound_owned_and_benchmark_routes(approved, monkeypatch, tmp_path, ref, scope, allowed):
    monkeypatch.setenv('GITHUB_JOB', 'qualify-image')
    monkeypatch.setenv('GITHUB_REF', ref)
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', f'{gate.REPO}/{gate.QUALIFICATION}@{ref}')
    monkeypatch.setenv('NICO_IMAGE_SCOPE', scope)
    path = tmp_path / 'handoff.json'
    path.write_text(json.dumps(dict(schema='nico.qualified-image-handoff.v3', source_sha='a'*40)))
    if allowed:
        gate.check_checkout('qualify-image')
    else:
        with pytest.raises(ValueError):
            gate.check_checkout('qualify-image')
    if ref == gate.MAIN and scope == 'full-benchmark':
        assert gate.anchor_handoff(path) == hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = json.loads(path.read_bytes())
        assert manifest['source_tree_sha'] == '7'*40 and manifest['qualification_run_id'] == 7891
    else:
        with pytest.raises(ValueError):
            gate.anchor_handoff(path)


@pytest.mark.parametrize('fault', [None, 'digest', 'anchor', 'member', 'size'])
def test_actual_zip_is_hashed_before_extraction(approved, tmp_path, monkeypatch, fault):
    archive = tmp_path / 'upload.zip'
    target = tmp_path / 'download'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('handoff.json', b'{}')
        z.writestr('collection/control.json', b'data')
        if fault == 'member':
            z.writestr('unexpected.txt', b'x')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    anchor = hashlib.sha256(b'{}').hexdigest()
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', '1'*64 if fault == 'digest' else digest)
    monkeypatch.setenv('NICO_IMAGE_HANDOFF_SHA256', '1'*64 if fault == 'anchor' else anchor)
    if fault == 'size':
        monkeypatch.setattr(gate, 'MAX_HANDOFF', 1)
    if fault:
        with pytest.raises(ValueError):
            gate.extract_handoff(archive, target)
        if fault in ('digest', 'size'):
            assert not target.exists()
    else:
        gate.extract_handoff(archive, target)
        assert (target / 'collection/control.json').read_bytes() == b'data'


def test_clean_pull_requires_its_own_workflow_and_run(trusted, monkeypatch):
    assert 'verify-image' not in workflow(PUBLISH)['jobs']
    data = workflow('cpp-full-project-retrieval.yml')
    assert set(data['on']) == {'workflow_dispatch'}
    assert list(data['jobs']) == ['verify-image']
    job = data['jobs']['verify-image']
    assert job['permissions'] == {'contents': 'read', 'actions': 'read', 'packages': 'read'}
    sequence = json.dumps(job['steps'])
    assert sequence.index('cpp_publication_gate.py verify-image') < sequence.index('/zip')
    assert sequence.index('cpp_publication_gate.py verify-downloads') < sequence.index('NICO_IMAGE_PULL_TOKEN')
    assert 'NICO_IMAGE_PUBLICATION_TOKEN' not in sequence
    assert 'DockerRootDir' in sequence


def test_publication_cannot_attest_its_own_pull(trusted, monkeypatch):
    monkeypatch.setenv('GITHUB_JOB','verify-image')
    with pytest.raises(ValueError, match='identity'):
        release.identity('verify')


@pytest.fixture
def retrieval(approved, monkeypatch):
    monkeypatch.setenv('GITHUB_JOB', 'verify-image')
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', release.RETRIEVAL_WORKFLOW)
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_SHA256', 'd'*64)
    run = dict(approved['actions/runs/456'], id=12345, path=gate.PUBLICATION)
    artifact = dict(approved['actions/artifacts/789'], id=790, digest='sha256:'+'8'*64,
                    name='cpp-image-publication-'+'a'*40+'-12345')
    artifact['workflow_run'] = dict(artifact['workflow_run'], id=12345)
    intent = dict(name='cpp-image-publication-intent-'+'b'*64, expired=False)
    del approved['actions/artifacts?name=cpp-image-publication-intent-'+'b'*64]
    approved['actions/runs/12345'] = run
    approved['actions/artifacts/790'] = artifact
    approved['actions/runs/12345/artifacts?per_page=100'] = dict(total_count=2, artifacts=[artifact, intent])
    return approved


@pytest.mark.parametrize('fault', [None, 'A-substituted', 'B-substituted', 'same-A-C', 'same-B-C', 'same-archive',
    'expired-A', 'wrong-B-attempt', 'wrong-B-source', 'wrong-B-archive', 'copied-B', 'missing-intent', 'truncated'])
def test_retrieval_rechecks_both_actions_runs(retrieval, monkeypatch, fault):
    records = retrieval
    if fault == 'A-substituted':
        monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_RUN_ID', '12345')
    if fault == 'B-substituted':
        records['actions/runs/12345']['path'] = gate.QUALIFICATION
    if fault == 'same-A-C':
        monkeypatch.setenv('GITHUB_RUN_ID', '456')
    if fault == 'same-B-C':
        monkeypatch.setenv('GITHUB_RUN_ID', '12345')
    if fault == 'same-archive':
        monkeypatch.setenv('NICO_IMAGE_PUBLICATION_ARTIFACT_ID', '789')
    if fault == 'expired-A':
        records['actions/artifacts/789']['expired'] = True
    if fault == 'wrong-B-attempt':
        records['actions/runs/12345']['run_attempt'] = 2
    if fault == 'wrong-B-source':
        records['actions/runs/12345']['head_sha'] = 'f'*40
    if fault == 'wrong-B-archive':
        records['actions/artifacts/790']['digest'] = 'sha256:'+'1'*64
    if fault == 'copied-B':
        records['actions/artifacts/790']['workflow_run']['id'] = 456
    if fault == 'missing-intent':
        records['actions/runs/12345/artifacts?per_page=100']['artifacts'][1]['expired'] = True
    if fault == 'truncated':
        records['actions/runs/12345/artifacts?per_page=100']['total_count'] += 1
    if fault:
        with pytest.raises(ValueError):
            gate.confirm_qualification(records.__getitem__, retrieval=True)
    else:
        paths = []
        gate.confirm_qualification(lambda path: paths.append(path) or records[path], retrieval=True)
        assert set(paths) == set(records)


@pytest.mark.parametrize('fault', [None, 'lean', 'source-tree', 'run', 'config', 'recipe', 'collection',
                                   'A-bytes', 'B-bytes', 'json'])
def test_clean_pull_checks_the_original_zip_and_publication_bytes(retrieval, monkeypatch, tmp_path, fault):
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()

    def archive(name, member, doc):
        raw = json.dumps(doc).encode()
        path = tmp_path/name
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr(member, raw)
        return digest(path.read_bytes()), digest(raw)

    recipe = tmp_path/'Dockerfile'
    recipe.write_bytes(b'owned inert recipe')
    image = dict(image_config_id='sha256:'+'6'*64, full_project_collection_sha256='7'*64,
                 recipe_sha256=digest(recipe.read_bytes()), source_sha='a'*40)
    manifest = dict(image, schema='nico.qualified-image-handoff.v3', source_tree_sha='7'*40,
                    qualification_run_attempt=1, qualification_run_id=456,
                    qualification_workflow_ref=gate.publication_pins()['qualification_workflow_ref'])
    if fault == 'lean':
        manifest['schema'] = 'nico.qualified-image-handoff.v1'
    if fault == 'source-tree':
        manifest['source_tree_sha'] = '4'*40
    if fault == 'run':
        manifest['qualification_run_id'] = 12345
    if fault == 'recipe':
        recipe.write_bytes(b'unreviewed change')
    a, anchor = archive('full-project.zip', 'handoff.json', manifest)
    monkeypatch.setenv('NICO_IMAGE_HANDOFF_SHA256', anchor)
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', a)
    receipt = dict(image, **gate.publication_pins(), handoff_sha256=anchor)
    if fault == 'config':
        receipt['image_config_id'] = 'sha256:'+'5'*64
    if fault == 'collection':
        receipt['full_project_collection_sha256'] = '9'*64
    b, publication = archive('publication.zip', 'publication.json', receipt)
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_ARTIFACT_SHA256', b)
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_SHA256', publication if fault != 'json' else '1'*64)
    if fault in ('A-bytes', 'B-bytes'):
        (tmp_path/('full-project.zip' if fault == 'A-bytes' else 'publication.zip')).write_bytes(b'changed')
    target = tmp_path/'incoming'
    if fault:
        with pytest.raises(ValueError):
            gate.verify_downloads(tmp_path, target, recipe)
        assert not target.exists()
    else:
        gate.verify_downloads(tmp_path, target, recipe)
        assert digest((target/'publication.json').read_bytes()) == publication
