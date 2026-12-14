"""Release boundary regressions; native Docker is exercised by the release job."""
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from nico.assessment_cpp_collection import validate_project_collection
from scripts import cpp_full_project_handoff as handoff
from scripts import cpp_full_project_release as release
from tests.test_cpp_assessment_collection import bundle


def retained(tmp_path, kind='undefined', image='sha256:'+'a'*64):
    receipt, read, kwargs = bundle(tmp_path, kind=kind, image=image)
    root = tmp_path / 'retained'
    (root / 'receipt.json').write_text(json.dumps(receipt))
    for name, key in zip(handoff.CONTRACTS, ('manifest_raw', 'baseline_raw', 'scope_raw')):
        (root / name).write_bytes(kwargs[key])
    decision = validate_project_collection(receipt, read, **kwargs)
    (root / 'collection-acceptance.json').write_text(json.dumps(decision))
    return root, kwargs, decision


@pytest.mark.parametrize('kind', [None, 'undefined'])
@pytest.mark.parametrize('fault', [None, 'owned_image', 'changed_collection'])
def test_composed_v3_export_binds_image_and_preserves_target_outcome(tmp_path, kind, fault):
    # Only native execution and Docker image saving are fixtures. The real
    # collection producer/validators, archive verifier and v3 export compose.
    from tests.test_cpp_worker_image_handoff import inputs, digest
    proof, metadata, recipe, output, save_image, calls = inputs.__wrapped__(tmp_path)
    image = metadata[0]['Id']
    root, kwargs, decision = retained(tmp_path, kind, image)
    original_files = {path.relative_to(root): path.read_bytes()
                      for path in root.rglob('*') if path.is_file()}
    proof['source_sha'] = kwargs['producer_source_sha']
    if fault == 'owned_image':
        proof['runtime_control']['contract']['image_digest'] = 'sha256:' + 'f' * 64
    proof['evidence_sha256'] = digest(proof)

    def exporter(expected, archive):
        save_image(expected, archive)
        if fault == 'changed_collection':
            (root / 'collection-acceptance.json').write_text('{}')

    if fault:
        error = ('image_handoff_control_mismatch' if fault == 'owned_image'
                 else 'image_collection_decision_mismatch')
        with pytest.raises(ValueError, match=error):
            handoff.export(root, proof, metadata, recipe, output,
                           source_sha=kwargs['producer_source_sha'], exporter=exporter)
        assert not output.exists()
        assert calls == ([] if fault == 'owned_image' else [image])
        expected_files = dict(original_files)
        if fault == 'changed_collection':
            expected_files[Path('collection-acceptance.json')] = b'{}'
        assert {path.relative_to(root): path.read_bytes()
                for path in root.rglob('*') if path.is_file()} == expected_files
        return

    result = handoff.export(root, proof, metadata, recipe, output,
                            source_sha=kwargs['producer_source_sha'], exporter=exporter)
    assert calls == [image]
    assert result['schema'] == 'nico.qualified-image-handoff.v3'
    assert result['image_config_id'] == image
    assert result['production_qualified'] is False
    assert result['registry_published'] is False
    assert json.loads((output / 'handoff.json').read_bytes()) == result
    assert json.loads((output / 'collection/collection-acceptance.json').read_bytes()) == decision
    assert decision['target_tests_passed'] is (kind is None)
    assert handoff.validate_collection(output / 'collection',
        source_sha=kwargs['producer_source_sha'], image=image) == result['full_project_collection_sha256']


@pytest.mark.parametrize('kind', [None, 'undefined'])
def test_native_collection_revalidated_and_target_failures_preserved(tmp_path, kind):
    root, kwargs, decision = retained(tmp_path, kind)
    copy = tmp_path / 'copy'
    digest = handoff.validate_collection(root, source_sha=kwargs['producer_source_sha'], image=kwargs['image'], retain=copy)
    assert digest == hashlib.sha256(handoff._canonical(decision)).hexdigest()
    assert handoff.validate_collection(copy, source_sha=kwargs['producer_source_sha'], image=kwargs['image']) == digest
    assert json.loads((copy / 'collection-acceptance.json').read_text())['target_tests_passed'] is (kind is None)


@pytest.mark.parametrize('fault', ['producer', 'image', 'decision', 'artifact', 'contract', 'symlink'])
def test_collection_tampering_rejected(tmp_path, fault):
    root, kwargs, _ = retained(tmp_path)
    source, image = kwargs['producer_source_sha'], kwargs['image']
    if fault == 'producer': source = 'e' * 40
    elif fault == 'image': image = 'sha256:' + 'f' * 64
    elif fault == 'decision': (root / 'collection-acceptance.json').write_text('{}')
    elif fault == 'artifact': next((root / 'artifacts').iterdir()).write_text('{}')
    elif fault == 'contract': (root / handoff.CONTRACTS[0]).write_text('{}')
    elif fault == 'symlink':
        target = root / 'receipt.json'; moved = tmp_path / 'moved.json'
        target.rename(moved); target.symlink_to(moved)
    with pytest.raises((ValueError, OSError)):
        handoff.validate_collection(root, source_sha=source, image=image)


@pytest.fixture
def trusted(monkeypatch):
    values = {'GITHUB_REPOSITORY': release.REPOSITORY, 'GITHUB_REPOSITORY_ID': '1282576027',
        'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
        'GITHUB_WORKFLOW_REF': release.WORKFLOW, 'GITHUB_WORKFLOW_SHA': 'a'*40,
        'GITHUB_SHA': 'a'*40, 'RUNNER_ENVIRONMENT': 'github-hosted',
        'NICO_IMAGE_SOURCE_SHA': 'a'*40, 'NICO_IMAGE_SOURCE_TREE_SHA': '7'*40,
        'NICO_IMAGE_QUALIFICATION_ARTIFACT_ID': '789', 'NICO_IMAGE_QUALIFICATION_RUN_ID': '456',
        'NICO_IMAGE_PUBLICATION_RUN_ID': '12345', 'NICO_IMAGE_PUBLICATION_ARTIFACT_ID': '790',
        'NICO_IMAGE_PUBLICATION_ARTIFACT_SHA256': '8'*64,
        'GITHUB_JOB': 'publish-image', 'GITHUB_RUN_ATTEMPT': '1', 'NICO_IMAGE_HANDOFF_SHA256': 'b'*64}
    for key, value in values.items(): monkeypatch.setenv(key, value)


def test_main_manual_release_identity(trusted):
    assert release.identity('publish') == ('a'*40, 'b'*64)


@pytest.mark.parametrize('key,value', [
    ('GITHUB_EVENT_NAME','pull_request'),
    ('GITHUB_REF','refs/heads/feat/cpp-full-project-capacity'), ('GITHUB_RUN_ATTEMPT','2'),
    ('GITHUB_WORKFLOW_SHA','c'*40), ('GITHUB_REPOSITORY_ID','1'),
    ('RUNNER_ENVIRONMENT','self-hosted'), ('GITHUB_WORKFLOW_REF','other'),
    ('GITHUB_JOB','qualify-image'), ('NICO_IMAGE_HANDOFF_SHA256','')])
def test_wrong_release_context_rejected(trusted, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')




def test_marked_main_push_cannot_publish(trusted, monkeypatch, tmp_path):
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({
        'ref': 'refs/heads/main',
        'head_commit': {'message': 'Release exact C++ worker [cpp-qualify]'},
    }))
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')


@pytest.mark.parametrize('payload', [
    {'ref': 'refs/heads/main', 'head_commit': {'message': 'ordinary main push'}},
    {'ref': 'refs/heads/main', 'head_commit': None},
    {},
])
def test_unmarked_or_incomplete_push_release_identity_rejected(
    trusted, monkeypatch, tmp_path, payload
):
    event = tmp_path / 'event.json'
    event.write_text(json.dumps(payload))
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')


def test_push_release_identity_rejects_missing_or_malformed_event(
    trusted, monkeypatch, tmp_path
):
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.delenv('GITHUB_EVENT_PATH', raising=False)
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')
    event = tmp_path / 'event.json'
    event.write_text('{')
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))
    with pytest.raises(ValueError, match='identity'):
        release.identity('publish')


def test_legacy_handoff_cannot_publish_from_new_controller(trusted, tmp_path):
    (tmp_path / 'handoff.json').write_text(json.dumps({'source_sha':'a'*40,'schema':'nico.qualified-image-handoff.v1'}))
    with pytest.raises(ValueError, match='source_mismatch'):
        release.publish(tmp_path, 'unused', tmp_path/'out', command=lambda *a,**k: pytest.fail('Docker reached'))


def test_release_workflow_separates_collection_from_write_authority():
    path = Path(__file__).parents[1] / '.github/workflows/cpp-full-project-release.yml'
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'workflow_dispatch'}
    jobs = workflow['jobs']
    assert list(jobs) == ['qualify-image']
    assert workflow['permissions'] == {'contents':'read'}
    assert 'permissions' not in jobs['qualify-image']
    publication = yaml.load(path.with_name('cpp-full-project-publication.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(publication['on']) == {'workflow_dispatch'}
    assert publication['jobs']['publish-image']['permissions']['packages'] == 'write'
    retrieval = yaml.load(path.with_name('cpp-full-project-retrieval.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(retrieval['on']) == {'workflow_dispatch'}
    assert retrieval['jobs']['verify-image']['permissions']['packages'] == 'read'
    assert publication['jobs']['publish-image']['needs'] == 'verify-qualification'
    assert 'verify-image' not in publication['jobs']
    runs = '\n'.join(s.get('run','') for s in jobs['qualify-image']['steps'])
    assert '--accept-completed-collection' in runs
    assert 'qualify_cppcheck_worker_control --image "$(cat full-project-image-id.txt)"' in runs
    assert 'docker/assessment-full-project-fuzz.Dockerfile' in runs
    assert 'cpp_full_project_handoff import' in runs
    assert 'inputs.handoff_sha256' in publication['env']['NICO_IMAGE_HANDOFF_SHA256']
    assert 'full-project-image-handoff-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}' in path.read_text()


def test_integration_runs_composed_handoff_checks_before_native_qualification():
    path = Path(__file__).parents[1] / '.github/workflows/cpp-full-project-integration.yml'
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    steps = workflow['jobs']['contract-regressions']['steps']
    import shlex
    command = next(line.strip() for step in steps for line in step.get('run', '').splitlines()
                   if line.strip().startswith('python -m pytest '))
    selection = set(shlex.split(command))
    assert {'tests/test_cpp_full_project_release.py', 'tests/test_cpp_worker_image_handoff.py',
            'tests/test_cpp_worker_image_promotion.py', 'tests/test_cpp_worker_image_release.py'} <= selection

# The archive fixture is inert; native collection validation above uses actual
# retained producer outputs and is independently tested against tampering.
from tests.test_cpp_worker_image_promotion import package, publish


@pytest.mark.parametrize('corrupt', [False, True])
def test_v3_promotion_requires_reconstructed_collection_before_docker(package, tmp_path, monkeypatch, corrupt):
    directory, _, recipe, image = package
    manifest_path = directory / 'handoff.json'
    manifest = json.loads(manifest_path.read_bytes())
    manifest.update(schema='nico.qualified-image-handoff.v3', full_project_collection_sha256='c'*64)
    manifest_path.write_bytes(handoff._canonical(manifest))
    checked = []
    def revalidate(root, *, source_sha, image):
        assert root == directory / 'collection'
        assert source_sha == 'a'*40 and image == package[3]
        checked.append(True)
        return 'e'*64 if corrupt else 'c'*64
    monkeypatch.setattr(handoff, 'validate_collection', revalidate)
    anchored = (directory, hashlib.sha256(manifest_path.read_bytes()).hexdigest(), recipe, image)
    if corrupt:
        with pytest.raises(ValueError, match='qualification_mismatch'):
            publish(anchored, tmp_path)
        assert not (tmp_path/'promotion').exists()
    else:
        result, calls = publish(anchored, tmp_path)
        assert result['full_project_collection_sha256'] == 'c'*64
        assert result['image_manifest'].endswith('@sha256:'+'d'*64)
        assert result['production_qualified'] is False
        assert calls
    assert checked == [True]

from tests.test_cpp_worker_image_release import receipt


@pytest.mark.parametrize('fault', [None, 'cached', 'pull', 'config', 'manifest', 'source'])
def test_new_controller_clean_authenticated_retrieval_boundaries(trusted, receipt, tmp_path, monkeypatch, fault):
    monkeypatch.setenv('GITHUB_JOB', 'verify-image')
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', release.RETRIEVAL_WORKFLOW)
    monkeypatch.setenv('GITHUB_RUN_ID', '55555')
    monkeypatch.setenv('NICO_IMAGE_PULL_TOKEN', 'owned-inert-pull-token')
    monkeypatch.delenv('GITHUB_TOKEN', raising=False)
    monkeypatch.delenv('NICO_IMAGE_PUBLICATION_TOKEN', raising=False)
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'e' * 64)
    value = dict(receipt[1], **release._qualification(), full_project_collection_sha256='1' * 64,
                 recipe_sha256='2' * 64)
    if fault in {'manifest', 'source'}:
        if fault == 'manifest': value['image_manifest'] = 'ghcr.io/foreign/image@sha256:'+'d'*64
        else: value['source_sha'] = 'e'*40
    receipt[0].write_text(json.dumps(value))
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_SHA256', hashlib.sha256(receipt[0].read_bytes()).hexdigest())
    calls = []
    def command(argv, **kwargs):
        assert 'NICO_IMAGE_PULL_TOKEN' not in release.os.environ
        assert 'owned-inert-pull-token' not in ' '.join(argv)
        calls.append(argv)
        if 'ls' in argv and fault == 'cached': return b'sha256:cached\n'
        if 'login' in argv: assert kwargs['input_bytes'] == b'owned-inert-pull-token\n'
        if 'pull' in argv:
            assert argv[-1] == receipt[1]['image_manifest']
            if fault == 'pull': raise ValueError('secret-bearing remote failure')
        if 'inspect' in argv:
            return json.dumps([{'Id': 'sha256:'+'f'*64 if fault == 'config' else receipt[1]['image_config_id'],
                'Os':'linux','Architecture':'amd64'}]).encode()
        return b''
    if fault:
        with pytest.raises(ValueError):
            release.verify(receipt[0], tmp_path/'result', command=command, registry_probe=lambda:403)
        if fault in {'manifest','source'}:
            assert calls == []
            return
        result = json.loads((tmp_path/'result/verification.json').read_text())
        assert result['image_pull_verified'] is False
        assert result['failure_stage'] == {'cached':'inventory','pull':'pull','config':'inspect'}[fault]
    else:
        result = release.verify(receipt[0], tmp_path/'result', command=command, registry_probe=lambda:403)
        assert result['state'] == 'published_and_retrieved' and result['image_pull_verified'] is True
        assert result['registry_access_mode'] == 'actions_package_token'
        assert result['anonymous_token_http_status'] == 403
        assert result['source_sha'] == result['controller_source_sha'] == 'a'*40
    assert result['anonymous_pull_verified'] is False and result['production_qualified'] is False
    assert 'owned-inert-pull-token' not in json.dumps(result) and 'secret-bearing' not in json.dumps(result)
    assert not list((tmp_path/'result').glob('private-*'))


def test_lean_publication_is_not_a_full_project_image(trusted, receipt, tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_JOB', 'verify-image')
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', release.RETRIEVAL_WORKFLOW)
    monkeypatch.setenv('GITHUB_RUN_ID', '55555')
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'e' * 64)
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_SHA256', hashlib.sha256(receipt[0].read_bytes()).hexdigest())
    with pytest.raises(ValueError, match='image_release_publication_invalid'):
        release.verify(receipt[0], tmp_path / 'result',
                       command=lambda *a, **k: pytest.fail('lean receipt reached Docker'))


def test_publication_retrieval_and_service_share_exact_identity(trusted, package, tmp_path, monkeypatch):
    from nico.assessment_cpp_release_binding import release_binding
    from tests.test_cpp_worker_image_promotion import fake_docker

    directory, _, recipe, image = package
    manifest = json.loads((directory / 'handoff.json').read_bytes())
    from nico.assessment_cpp_release_binding import QUALIFICATION_WORKFLOW
    manifest.update(schema='nico.qualified-image-handoff.v3', full_project_collection_sha256='c' * 64,
                    qualification_run_id=456, qualification_run_attempt=1, source_tree_sha='7'*40, qualification_workflow_ref=QUALIFICATION_WORKFLOW)
    (directory / 'handoff.json').write_bytes(handoff._canonical(manifest))
    (directory / 'collection').mkdir()
    for name in handoff.CONTRACTS:
        (directory / 'collection' / name).write_bytes((Path('tests/fixtures/cpp') / name).read_bytes())
    monkeypatch.setattr(handoff, 'validate_collection', lambda *a, **k: 'c' * 64)
    anchor = hashlib.sha256((directory / 'handoff.json').read_bytes()).hexdigest()
    monkeypatch.setenv('NICO_IMAGE_HANDOFF_SHA256', anchor)
    monkeypatch.setenv('GITHUB_RUN_ID', '12345')
    monkeypatch.setenv('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'e' * 64)
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_TOKEN', 'inert')
    monkeypatch.delenv('GITHUB_TOKEN', raising=False)
    monkeypatch.delenv('NICO_IMAGE_PULL_TOKEN', raising=False)
    publication = tmp_path / 'promotion/publication.json'
    calls = []
    docker = fake_docker(image, calls)

    def command(argv, **kwargs):
        if 'push' in argv:
            kwargs['receipt_probe'] = publication
        return docker(argv, **kwargs)

    released = release.publish(directory, recipe, publication.parent, command=command)
    assert released['recipe_sha256'] == hashlib.sha256(recipe.read_bytes()).hexdigest()
    monkeypatch.setenv('GITHUB_JOB', 'verify-image')
    monkeypatch.setenv('GITHUB_WORKFLOW_REF', release.RETRIEVAL_WORKFLOW)
    monkeypatch.setenv('GITHUB_RUN_ID', '55555')
    monkeypatch.setenv('NICO_IMAGE_PUBLICATION_SHA256', hashlib.sha256(publication.read_bytes()).hexdigest())
    calls.clear()
    for key, value in [('NICO_IMAGE_PUBLICATION_RUN_ID', '12346'), ('NICO_IMAGE_QUALIFICATION_RUN_ID', '457'),
                       ('NICO_IMAGE_SOURCE_TREE_SHA', '8'*40), ('NICO_IMAGE_QUALIFICATION_ARTIFACT_ID', '777'), ('NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256', 'f' * 64),
                       ('NICO_IMAGE_PUBLICATION_SHA256', 'f' * 64)]:
        with monkeypatch.context() as changed:
            changed.setenv(key, value)
            with pytest.raises(ValueError, match='publication_invalid'):
                release.verify(publication, tmp_path/'result', command=command)
            assert not calls
    release.verify(publication, tmp_path/'result', command=command)
    raw = (tmp_path/'result/verification.json').read_bytes()
    verified = json.loads(raw)
    assert [verified[f'{stage}_run_id'] for stage in ('qualification', 'publication', 'retrieval')] == [456, 12345, 55555]
    assert verified['publication_sha256'] == hashlib.sha256(publication.read_bytes()).hexdigest()
    env = {'NICO_CPP_CONFIGURE_FIRST_' + name: value for name, value in {
        'QUALIFIED_RELEASE': 'a'*40, 'IMAGE_CONFIG_ID': image, 'QUALIFICATION_RUN_ID': '456', 'QUALIFIED_TREE_SHA': '7'*40,
        'QUALIFICATION_ARTIFACT_SHA256': 'e'*64, 'RETRIEVAL_JSON': raw.decode(),
        'RETRIEVAL_SHA256': hashlib.sha256(raw).hexdigest()}.items()}
    assert release_binding(env, 'a'*40) == {
        'source_sha': 'a'*40, 'image_config_id': image, 'image_manifest': released['image_manifest'],
        'qualification_run_id': 456, 'qualification_artifact_sha256': 'e'*64,
        'source_tree_sha': '7'*40, 'retrieval_sha256': hashlib.sha256(raw).hexdigest()}
    assert release_binding(env, 'f'*40) is None
    for key in env:
        assert release_binding({**env, key: env[key] + '0'}, 'a'*40) is None


@pytest.mark.parametrize('key,value', [
    ('schema', 'nico.image-retrieval.v2'), ('workflow_ref', 'wrong'), ('qualification_run_id', True),
    ('qualification_artifact_sha256', 'a'*64), ('source_sha', 'f'*40), ('controller_source_sha', 'e'*40),
    ('image_manifest', 'other'), ('image_config_id', 'sha256:' + 'f'*64), ('full_project_collection_sha256', None),
    ('recipe_sha256', ''), ('registry_published', 1), ('production_qualified', True),
    ('anonymous_pull_verified', True), ('failure_stage', 'pull'), ('image_pull_verified', False),
])
def test_retrieval_pin_alone_does_not_authorize_incomplete_or_mixed_evidence(key, value):
    from nico.assessment_cpp_release_binding import release_binding
    from tests.cpp_release_fixture import retrieval_settings
    from tests.test_cpp_production_selection import env
    settings = env()
    settings.update(retrieval_settings(settings))
    assert release_binding(settings, 'a'*40)
    data = json.loads(settings['NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON'])
    data[key] = value
    raw = handoff._canonical(data) + b'\n'
    settings.update(NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON=raw.decode(),
                    NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_SHA256=hashlib.sha256(raw).hexdigest())
    assert release_binding(settings, 'a'*40) is None
