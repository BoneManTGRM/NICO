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
