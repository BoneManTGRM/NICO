"""Synthetic authored conformance copy; not a replay of the unavailable M3 fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.owned_worker_environment import owned_worker_environment


@pytest.mark.parametrize("reason_code", ["persisted_witness_unavailable", "source_evidence_binding_unverified"])
def test_final_worker_pdf_localizes_composed_measurement_contract(tmp_path, monkeypatch, reason_code):
    from nico.source_function_conformance_v1 import build_conformance
    from nico.source_function_witness_v1 import current_witness
    from test_source_function_measurement_report_v1 import collected

    witness = None
    if reason_code == "source_evidence_binding_unverified":
        # A real persisted witness cannot bind to the missing identity below.
        collected(monkeypatch, tmp_path)
        witness = current_witness()
        assert witness is not None
    value = build_conformance({}, {}, {}, witness=witness)
    assert value["reason_code"] == reason_code
    assert value["status"] == "unavailable" and value["combined"] is None

    root=Path(__file__).resolve().parents[1]
    script=r'''
from nico.api import final_report_worker_bootstrap
import base64,copy,hashlib,io,json,os,sys
from pathlib import Path
from pypdf import PdfReader
from nico.source_function_measurement_report_v1 import measurement_tables, UNAVAILABLE
from nico.source_function_conformance_report_v1 import integrate_conformance, CONFORMANCE_LIMITATIONS
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from nico.comprehensive_exact_artifact_hash_binding_v1 import _validate_exact_artifact_hashes
from tests.test_v2_premium_report_renderer import _package
value=json.load(sys.stdin)
tables=integrate_conformance(measurement_tables({}, {}, {}),value)
assert tables[0]['rows'][0][1]==UNAVAILABLE+'; function complexity conformance: unavailable'
package=_package('es-MX')
package['json']['stage_summaries']=[{
 'stage_id':'architecture_and_data_flow','title':'Architecture and Data Flow','status':'complete',
 'summary':'Repository tests do not establish production user journeys.',
 'evidence':[], 'findings':[], 'unavailable':[], 'structured_tables':tables,
}]
package['json']['stage_summaries'].append({
 'stage_id':'functional_qa','title':'Functional QA','status':'not_assessed',
 'summary':'Repository tests do not establish production user journeys.',
 'evidence':[], 'findings':[], 'unavailable':[],
})
def render(package, language):
    original=copy.deepcopy(package)
    result=rebuild_client_artifacts(package)
    assert package==original
    _validate_exact_artifact_hashes(result)
    assert result['human_review_required'] is True and result['client_delivery_allowed'] is False
    pdf=base64.b64decode(result['pdf_base64'],validate=True)
    entry, = [a for a in result['artifact_manifest']['artifacts'] if a['artifact_type']=='comprehensive_pdf']
    assert entry['sha256']==hashlib.sha256(pdf).hexdigest() and entry['size_bytes']==len(pdf)
    Path(os.environ['NICO_HOME'],f'synthetic-conformance-{language}.pdf').write_bytes(pdf)
    text=' '.join(' '.join(page.extract_text() or '' for page in PdfReader(io.BytesIO(pdf)).pages).split())
    Path(os.environ['NICO_HOME'],f'synthetic-conformance-{language}.txt').write_text(text)
    assert any(stage.get('structured_tables')==tables for stage in result['json']['stage_summaries'])
    return text

text=render(package, 'es')
assert 'Disponibilidad de las mediciones de funciones' in text
assert 'Estado Mediciones de funciones no disponibles' in text
assert 'Mediciones de funciones no disponibles' in text
assert 'conformidad de complejidad de funciones: no disponible' in text
assert 'La velocidad de entrega no está establecida.' in text
assert 'marginales separados' in text and 'sin inferencia conjunta' in text
if value['reason_code'] == 'persisted_witness_unavailable':
    assert 'No se pudo verificar de forma independiente la recopilación persistente del código fuente exacto.' in text
else:
    assert 'Se requiere un contrato de recopilación verificado' in text
for leak in ('Function measurements','function complexity conformance:', 'Conformance limitations',
             'Conformance qualification', 'A verified collection contract','A verificada',
             'The persisted exact-source collection', 'Delivery velocity is not established'):
 assert leak not in text,leak
assert 'CC<=20' in text and 'nesting<=4' in text
assert 'NOT_ASSESSED' not in text
assert 'NO EVALUADO' in text
english=_package('en')
english['json']['stage_summaries']=copy.deepcopy(package['json']['stage_summaries'])
control=render(english, 'en')
assert 'Status Function measurements unavailable' in control
assert value['reason'] in control
'''
    result=subprocess.run([sys.executable,'-c',script],cwd=root,input=json.dumps(value),
        env=owned_worker_environment(root,tmp_path,os.environ),capture_output=True,text=True,timeout=180)
    assert result.returncode==0,result.stdout+result.stderr


def test_authored_composition_is_exact_and_unknown_or_supplied_copy_is_not_rewritten():
    from nico.comprehensive_spanish_function_measurement_copy_v1 import translate_function_measurement_copy
    from nico.source_function_measurement_report_v1 import LIMITS, UNAVAILABLE
    from nico.source_function_conformance_report_v1 import CONFORMANCE_LIMITATIONS
    from nico.source_function_conformance_v1 import LIMITATIONS
    combined=translate_function_measurement_copy(LIMITS+' '+CONFORMANCE_LIMITATIONS)
    assert 'CC<=20' in combined and 'nesting<=4' in combined and 'sin inferencia conjunta' in combined
    assert 'no está establecida' in combined
    full=translate_function_measurement_copy(LIMITATIONS)
    for literal in ('CC<=20','Nesting<=4','sum(CC-1)','Python','C++'):
        assert literal in full
    for raw in (UNAVAILABLE+'; function complexity conformance: unexpected',
                'Client supplied: '+UNAVAILABLE,
                CONFORMANCE_LIMITATIONS+' supplied tail'):
        assert translate_function_measurement_copy(raw) is None


def test_every_authored_qualification_reason_has_an_exact_translation():
    from nico.comprehensive_spanish_function_measurement_copy_v1 import translate_function_measurement_copy
    from nico.source_function_conformance_v1 import _QUALIFICATION_REASONS

    for reason in _QUALIFICATION_REASONS.values():
        translated = translate_function_measurement_copy(reason)
        assert translated and translated != reason
        assert translate_function_measurement_copy('Client supplied: ' + reason) is None
