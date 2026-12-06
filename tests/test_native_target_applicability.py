from copy import deepcopy

import pytest

from nico.scanner_applicability_v1 import normalize_scanner_applicability_canonical as normalize


def source(prior=False, exact=True, count=1):
    return {'scanner_execution_records': [
        {'scanner_name': 'eslint', 'completed': True, 'state': 'completed',
         'exact_commit_match': exact, 'execution_provenance': {'coverage': {
             'status': 'reported_native_targets', 'reported_target_count': count}}},
        {'scanner_name': 'npm-audit', 'completed': False,
         'state': 'not_applicable' if prior else 'unavailable',
         'failure_reason': 'No package-lock.json with an adjacent package.json was found.'}
    ]}


def test_native_eslint_targets_prevent_missing_lockfile_from_hiding_npm_audit():
    value = source()
    before = deepcopy(value)
    result = normalize(value)
    assert not result['not_applicable_scanner_records']
    npm = result['scanner_execution_records'][1]
    assert npm['state'] == 'unavailable' and npm['completed'] is False
    assert value == before


def test_positive_target_evidence_corrects_a_stale_inapplicable_projection():
    value = source(prior=True)
    before = deepcopy(value)
    result = normalize(value)
    npm = result['scanner_execution_records'][1]
    # Native JavaScript targets do not establish a dependency manifest.
    assert npm['state'] == 'unavailable' and npm['applicable'] is None
    assert npm['applicability_state'] == 'applicability_unproven'
    assert npm['verified'] is False and npm['evidence_required'] is True
    assert npm['prior_applicability_reason']
    assert normalize(result)['scanner_execution_records'] == result['scanner_execution_records']
    assert value == before


def test_unverified_or_empty_target_evidence_does_not_invent_node_sources():
    for value in (source(exact=False), source(count=0)):
        result = normalize(value)
        assert result['assessment']['scanner_applicability_summary']['repository_signals']['node_source'] is False


def _cpp_report():
    identity = {'run_id': 'owned-run', 'commit_sha': 'a' * 40, 'repository': 'owned/control',
                'customer_id': 'owner', 'project_id': 'project'}
    digest = 'd' * 64
    row = {
        'tool': 'cppcheck', 'state': 'partial', 'completed': False, 'current_run': True,
        'exact_commit_match': True, 'execution_observed_for_this_report': True, 'raw_artifact_retention_complete': True,
        'run_id': identity['run_id'], 'commit_sha': identity['commit_sha'], 'scan_id': 'owned-scan',
        'raw_artifact_sha256': digest, 'cppcheck_source_coverage': {'observed_target_count': 2},
        'worker_provenance': {'profile': 'cpp-full-project-v1', 'receipt_sha256': digest, 'identity': {
            'run_id': identity['run_id'], 'revision': identity['commit_sha'], 'scan_id': 'owned-scan',
            'repository_id': identity['repository'], 'customer_id': identity['customer_id'],
            'project_id': identity['project_id']}},
    }
    return {'identity': identity, 'scanner_execution_records': [row]}


@pytest.mark.parametrize('profile', ['cpp-full-project-v1', 'cpp-configure-first-v2'])
def test_bound_cppcheck_targets_establish_input_applicability_only(profile):
    report = _cpp_report()
    report['scanner_execution_records'][0]['worker_provenance']['profile'] = profile
    before = deepcopy(report)
    normalized = normalize(report)
    row, = normalized['scanner_execution_records']
    assert row['applicability_state'] == 'applicable'
    assert normalized['assessment']['scanner_applicability_summary']['repository_signals']['cpp_source'] is True
    assert row['completed'] is False and row['execution_state'] == 'partial'
    assert report == before


@pytest.mark.parametrize(('path', 'replacement'), [
    (('current_run',), False),
    (('exact_commit_match',), False),
    (('execution_observed_for_this_report',), False),
    (('raw_artifact_retention_complete',), False),
    (('worker_provenance', 'profile'), 'unknown'),
    (('worker_provenance', 'profile'), []),
    (('worker_provenance', 'receipt_sha256'), 'e' * 64),
    (('worker_provenance', 'identity', 'revision'), 'b' * 40),
    (('worker_provenance', 'identity', 'run_id'), 'other'),
    (('worker_provenance', 'identity', 'scan_id'), 'other'),
    (('worker_provenance', 'identity', 'repository_id'), 'other/repo'),
    (('worker_provenance', 'identity', 'customer_id'), 'other'),
    (('worker_provenance', 'identity', 'project_id'), 'other'),
    (('cppcheck_source_coverage', 'observed_target_count'), 0),
    (('cppcheck_source_coverage', 'observed_target_count'), True),
])
def test_unbound_cppcheck_targets_leave_applicability_unproven(path, replacement):
    report = _cpp_report()
    target = report['scanner_execution_records'][0]
    for field in path[:-1]:
        target = target[field]
    target[path[-1]] = replacement
    row, = normalize(report)['scanner_execution_records']
    assert row['applicability_state'] == 'applicability_unproven' and row['completed'] is False


def test_malformed_shared_revision_does_not_establish_cppcheck_applicability():
    report = _cpp_report()
    row, = report['scanner_execution_records']
    report['identity']['commit_sha'] = row['commit_sha'] = row['worker_provenance']['identity']['revision'] = 'main'
    assert normalize(report)['scanner_execution_records'][0]['applicability_state'] == 'applicability_unproven'


@pytest.mark.parametrize('scope', ['identity', 'cpp_worker_child', 'both'])
def test_cppcheck_rejects_different_expected_scan(scope):
    report = _cpp_report()
    if scope == 'both':
        report['cpp_worker_child'] = {'identity': {'scan_id': 'owned-scan'}}
    if scope in ('identity', 'both'):
        report['identity']['scan_id'] = 'different-scan'
    else:
        report['cpp_worker_child'] = {'identity': {'scan_id': 'different-scan'}}
    assert normalize(report)['scanner_execution_records'][0]['applicability_state'] == 'applicability_unproven'


@pytest.mark.parametrize('field', ['repository', 'project_id', 'customer_id'])
def test_cppcheck_rejects_explicit_row_scope_conflict(field):
    report = _cpp_report()
    report['scanner_execution_records'][0][field] = 'different'
    assert normalize(report)['scanner_execution_records'][0]['applicability_state'] == 'applicability_unproven'


def test_older_report_with_only_run_and_revision_uses_bound_worker_scope():
    report = _cpp_report()
    report['identity'] = {k: report['identity'][k] for k in ('run_id', 'commit_sha')}
    assert normalize(report)['scanner_execution_records'][0]['applicability_state'] == 'applicable'


def test_native_inventory_must_match_the_report_commit(tmp_path):
    from nico.node_scanner_applicability_v1 import inspect_node_inputs

    (tmp_path / 'ordinary.py').write_text('value = 2\n')
    revision = 'a' * 40
    row = {'tool': 'cppcheck', 'commit_sha': revision, 'state': 'not_applicable',
           'execution_observed_for_this_report': False,
           'applicability_evidence': inspect_node_inputs(tmp_path, revision)}
    def observed(commit):
        return normalize({'identity': {'commit_sha': commit}, 'scanner_execution_records': [row]})['requested_scanner_records'][0]
    assert observed(revision)['applicability_state'] == 'not_applicable'
    assert observed('b' * 40)['applicability_state'] == 'applicability_unproven'
    assert observed('b' * 40)['evidence_required'] is True


@pytest.mark.parametrize(('drivers', 'checked_count'), [
    (('gcc',), 1), (('g++',), 1), (('gcc', 'g++'), 2), (('gcc', 'g++'), 1),
], ids=['c', 'cpp', 'mixed', 'mixed-partially-checked'])
def test_report_scope_counts_only_frozen_build_membership(drivers, checked_count):
    from hashlib import sha256
    from types import SimpleNamespace
    from nico.assessment_cpp_configure_first_projection import project_configure_first_record
    from nico.assessment_cpp_full_project import compilation_contexts
    from nico.assessment_worker_receipts import canonical_bytes
    from nico.native_build_report_status import describe_native_build

    # Inert owned source bytes and a simulated retained compilation database.
    # An archived C++ example is in every snapshot but in no build target.
    files = {'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.20)\n', 'docs/example.cpp': '// sample\n'}
    database = []
    for driver in drivers:
        path = 'value.c' if driver == 'gcc' else 'count.cpp'
        files[path] = 'int value(void) { return 1; }\n'
        source = '/work/source/' + path
        database.append({'directory': '/work/build', 'file': source,
                         'arguments': ['/usr/local/bin/' + driver, '-c', source, '-o', path + '.o']})
    targets = {path: sha256(data.encode()).hexdigest() for path, data in files.items()}
    contexts = compilation_contexts(canonical_bytes(database), targets, '/work/build')
    ids = [entry['context_id'] for entry in contexts['contexts']]
    checked = ids[:checked_count]
    compiler_digest = sha256(canonical_bytes(checked)).hexdigest()
    report = _cpp_report()
    row, = report['scanner_execution_records']
    row['worker_provenance']['profile'] = 'cpp-configure-first-v2'
    row['execution_observed_for_this_report'] = False
    row['cpp_build_evidence'] = {'profile': 'cpp-configure-first-v2', 'compiled': True,
        'configured_invocations': len(drivers), 'compilation_database_sha256': contexts['database_sha256'],
        'tests_executed': True, 'tests_passed': False, 'tests_discovered_count': 2, 'tests_executed_count': 2,
        'tests_passed_count': 1}
    row['cppcheck_source_coverage']['repository_build_executed'] = True
    receipt = {'target_hashes': targets, 'native': {'compilation_database_sha256': contexts['database_sha256']}}
    baseline_digest = sha256(b'owned baseline').hexdigest()
    row['worker_provenance']['native_artifacts'] = {
        'project-baseline-evidence': {'key': 'project-baseline-evidence', 'sha256': baseline_digest},
    }
    reconstruction = {
        'contexts': contexts, 'compiler': {'checked_contexts': checked, 'native_evidence_sha256': compiler_digest},
        'baseline': {'native_evidence_sha256': baseline_digest, 'failed': ['owned-test'], 'collection_complete': True},
        'analysis': {'complete': False, 'required_contexts': ids, 'analyzed_contexts': ids[:1]},
    }
    out = project_configure_first_record(row, SimpleNamespace(revision=report['identity']['commit_sha']), {},
                                         receipt, reconstruction)
    assert out['completed'] is False and out.get('verified_complete') is not True
    coverage = out['cppcheck_source_coverage']
    assert (coverage['requested_target_count'], coverage['observed_target_count']) == (len(drivers), 1)
    assert out['cpp_build_evidence']['baseline_native_evidence']['failed'] == ['owned-test']
    assert out['execution_observed_for_this_report'] is False
    stage = {'summary': '', 'evidence': [], 'unavailable': [], 'status': 'review_required'}
    report['scanner_execution_records'] = [out]
    for locale, summary in [('en', 'The compiler verified'), ('es-MX', 'El compilador verificó')]:
        chapter = describe_native_build(dict(report, report_language=locale), stage)
        connector = 'of' if locale == 'en' else 'de'
        assert f'{summary} {checked_count} {connector} {len(drivers)}' in chapter['summary']
        driver_label = 'Configured invocations by driver' if locale == 'en' else 'Invocaciones configuradas por compilador'
        assert f'{driver_label} (gcc: {drivers.count("gcc")}, g++: {drivers.count("g++")})' in chapter['summary']
        assert ('passed=1/2' if locale == 'en' else 'aprobadas=1/2') in chapter['summary']
    out['cpp_build_evidence']['compilation_scope']['database_sha256'] = 'e' * 64
    assert 'The compiler verified' not in describe_native_build(report, stage)['summary']


@pytest.mark.parametrize('failed', [False, True])
def test_verified_baseline_survives_absent_later_artifacts(tmp_path, failed):
    from gzip import compress
    from hashlib import sha256
    from unittest.mock import Mock
    from nico.assessment_cpp_configure_first_projection import reconstruct_configure_first
    from nico.assessment_worker_jobs import JobIdentity
    from tests.test_cpp_baseline_evidence import baseline_case

    raw, targets, configuration, image, native = baseline_case(tmp_path, failed=failed, freeze=True)
    report = _cpp_report()
    scope = report['identity']
    row, = report['scanner_execution_records']
    identity = JobIdentity(scope['customer_id'], scope['project_id'], scope['run_id'], row['scan_id'],
                           scope['repository'], scope['commit_sha'], 'b' * 64, 'c' * 40)
    key = 'project-baseline-evidence'
    compressed = compress(raw)
    ref = dict(key=key, artifact_id='scanartifact_owned', storage_backend='postgres', retained_bytes=len(raw),
               sha256=sha256(raw).hexdigest(), gzip_bytes=len(compressed), gzip_sha256=sha256(compressed).hexdigest())
    binding = dict(scope, scan_id=row['scan_id'], scanner_name='cppcheck:' + key)
    store = Mock()
    store.get.return_value = dict(compressed=compressed, compressed_bytes=len(compressed), sha256=ref['sha256'],
                                  gzip_sha256=ref['gzip_sha256'], binding=binding)
    receipt = {'native': dict(native, artifacts={key: ref}, complete_execution=False), 'target_hashes': targets}
    contract = {'configuration': configuration, 'image_digest': image}
    result = reconstruct_configure_first(identity, contract, receipt, store)
    assert result['analysis']['complete'] is False and result.get('compiler') is None
    assert result['baseline']['executed'] == ['owned_suite']
    assert result['baseline']['native_exit_code'] == (8 if failed else 0)
    assert result['baseline']['tests_passed'] is (not failed)
    from nico.assessment_cpp_configure_first_projection import project_configure_first_record
    from nico.native_build_report_status import describe_native_build
    row['execution_observed_for_this_report'] = False
    row['worker_provenance'].update(profile='cpp-configure-first-v2', native_artifacts={key: ref})
    row['cppcheck_source_coverage']['repository_build_executed'] = True
    row['cpp_build_evidence'] = {**native, 'profile': 'cpp-configure-first-v2'}
    report['scanner_execution_records'] = [project_configure_first_record(row, identity, contract, receipt, result)]
    observed, = report['scanner_execution_records']
    assert observed['completed'] is observed['execution_observed_for_this_report'] is False
    stage = {'summary': '', 'evidence': [], 'unavailable': [], 'status': 'review_required'}
    assert f'passed={0 if failed else 1}/1' in describe_native_build(report, stage)['summary']
    del observed['worker_provenance']['native_artifacts'][key]
    assert 'Native build input is unverified' in describe_native_build(report, stage)['summary']
    binding['run_id'] = 'another'
    with pytest.raises(ValueError, match='artifact_binding_invalid'):
        reconstruct_configure_first(identity, contract, receipt, store)
