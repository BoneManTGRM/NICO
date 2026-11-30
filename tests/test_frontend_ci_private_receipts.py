"""Exercise the publication boundary and the existing GitHub-authenticated importer."""
from dataclasses import replace
import io
import json
import zipfile

import pytest
import yaml

from nico import nico_ci_typescript_evidence_v1 as evidence
from test_nico_ci_typescript_evidence import ROOT, pack, project, retained, revise
from test_nico_ci_typescript_github import api, invoke, replace_archive


def test_frontend_ci_uploads_only_each_validated_file():
    workflow = yaml.load((ROOT / evidence.WORKFLOW).read_text(), Loader=yaml.BaseLoader)
    steps = workflow['jobs']['frontend']['steps']
    uploads = [step for step in steps if 'upload-artifact@' in step.get('uses', '')]
    assert len(uploads) == 2
    for upload, step_id in zip(uploads, ['typescript', 'npm_audit']):
        receipt = f'steps.{step_id}.outputs.receipt'
        assert upload['with']['path'] == '${{ ' + receipt + ' }}'
        assert receipt + " != ''" in upload['if']
        assert upload['with']['if-no-files-found'] == 'error'
        producer, = [step for step in steps if step.get('id') == step_id]
        assert producer['run'].index('nico_ci_typescript_evidence_v1.py') < producer['run'].index('GITHUB_OUTPUT')
        assert 'mktemp -d' in producer['run']
        if step_id == 'npm_audit':
            assert 'echo "receipt=$evidence/npm-audit-results.json"' in producer['run']


@pytest.mark.parametrize('damage', [None, 'tree', 'source_digest', 'attempt', 'raw_field', 'wrong_status', 'extra_file'])
def test_exact_run_and_schema_checked_before_acceptance(api, retained, damage):
    _, contents, _, context = retained
    receipt = evidence.make_public_receipt(contents, replace(context, source_tree='c' * 40))
    assert b'package-lock.json' not in evidence._canonical(receipt)
    if damage == 'tree':
        receipt['source_tree'] = '1' * 40
    if damage == 'attempt':
        receipt['run_attempt'] = '1'
    if damage == 'raw_field':
        receipt['diagnostics_text'] = 'private text'
    if damage == 'source_digest':
        receipt['source_inventory_sha256'] = '0' * 64
    if damage == 'wrong_status':
        receipt['clean'] = False
    members = {evidence.RECEIPT_FILE: evidence._canonical(receipt)}
    if damage == 'extra_file':
        members['typescript.log'] = b'Unexpected raw file'
    result = invoke(replace_archive(api, pack(members)))
    assert result['clean'] is (damage is None)
    assert result['status'] == ('incomplete' if damage else 'completed')
    assert (result.get('metadata_authenticated') is True) is (damage is None)


def test_private_bytes_verified_before_reduction(retained):
    _, contents, _, context = retained
    with pytest.raises(ValueError, match='manifest_mismatch'):
        evidence.make_public_receipt({**contents, 'typescript.log': b'wrong'}, replace(context, source_tree='c' * 40))


def test_incomplete_capture_drops_all_private_error_text(retained):
    def fail(record, native):
        record.update(status='incomplete', capture_complete=False, clean=False, reason='private diag',
                      native_stderr_base64='PRIVATE_STDERR')
        native.update(diagnostics_text='private diag')
    archive, context = revise(retained, fail)
    context = replace(context, check_outcome='failure', source_tree='c' * 40)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        receipt = evidence.make_public_receipt({name: z.read(name) for name in z.namelist()}, context)
    assert all(text not in evidence._canonical(receipt) for text in [b'PRIVATE_STDERR', b'private diag'])
    assert evidence.read_public_receipt(receipt, context)['status'] == 'incomplete'
    with pytest.raises(ValueError):
        evidence.read_public_receipt(receipt, replace(context, check_outcome='success'))


@pytest.mark.parametrize('case,code,valid', [
    ('clean', 0, True), ('low', 0, True), ('high', 1, True), ('high', 0, False),
    ('empty', 1, False), ('unavailable', 1, False), ('error', 1, False),
    ('bad_count', 0, False), ('bad_types', 0, False), ('clean', 2, False),
])
def test_npm_receipt_follows_observed_report_and_process(case, code, valid):
    counts = dict(info=0, low=0, moderate=0, high=0, critical=0, total=0)
    raw = {'auditReportVersion': 2, 'vulnerabilities': {}, 'metadata': {'vulnerabilities': counts}}
    if case in ('low', 'high'):
        counts[case] = counts['total'] = 1
        raw['vulnerabilities']['private package information'] = {'severity':case, 'via':['private finding text']}
    if case == 'empty':
        raw = {}
    if case == 'unavailable':
        raw = {'status': 'npm audit unavailable'}
    if case == 'error':
        raw['error'] = {'message':'private error'}
    if case == 'bad_count':
        counts['total'] = 1
    if case == 'bad_types':
        counts['total'] = False
    if not valid:
        with pytest.raises(ValueError):
            evidence.npm_audit_receipt(json.dumps(raw).encode(), code)
        return
    result = evidence.npm_audit_receipt(json.dumps(raw).encode(), code)
    from nico.artifact_evidence_v2 import _count_npm
    from nico.scanner_artifact_scoring import _npm_count, _scanner_manifest_from_files
    assert result['metadata']['vulnerabilities'] == counts
    assert _npm_count(result) == _count_npm(result) == counts['total']
    manifest = _scanner_manifest_from_files({'npm-audit-results.json': result}, {}, evidence.REPOSITORY)
    assert manifest['tools']['npm-audit']['status'] == 'completed'
    assert manifest['tools']['npm-audit']['finding_count'] == counts['total']
    assert result['status'] == ('completed_clean' if case == 'clean' else 'completed_with_findings')
    assert b'private' not in evidence._canonical(result)
