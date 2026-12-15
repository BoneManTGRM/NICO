"""E3/E4 proof through actual collectors, final reconstruction and composition."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json

import pytest
from pypdf import PdfReader

import test_source_architecture_profile_evidence as source_fixture
from test_client_report_completion_v2 import _package
from nico import comprehensive_report_package as report
from nico.comprehensive_native_providers import architecture_data_flow_provider, deployment_review_provider


def collected_package(monkeypatch, tmp_path, *, spanish=False):
    package = _package()
    canonical = package["json"]
    identity = dict(canonical["identity"])
    identity.update(customer_id="customer_render_test", project_id="project_render_test", report_language="es-MX" if spanish else "en")
    snapshot = {**identity, "status": "attached", "snapshot_id": "snapshot_render_test", "tree_sha": "b" * 40,
                "captured_at": "2026-09-08T10:00:00Z"}
    monkeypatch.setattr(source_fixture, "identities", lambda: (copy.deepcopy(identity), copy.deepcopy(snapshot)))
    context, repository, complexity, _ = source_fixture.collect("snapshot", monkeypatch, tmp_path)
    canonical["identity"] = identity
    canonical["repository_evidence"] = repository
    canonical["complexity_evidence"] = complexity
    from source_function_witness_fixture import architecture_from_persisted
    architecture = architecture_from_persisted(context,repository,complexity,tmp_path)
    canonical["stage_summaries"] = [
        report._stage_summary("deployment_and_infrastructure", deployment_review_provider(context)),
        report._stage_summary("architecture_and_data_flow", architecture),
    ]
    return package, repository["architecture_evidence"]["source_observation"]


def test_projection_keeps_full_observation_and_profile_without_flattening(monkeypatch, tmp_path):
    package, observation = collected_package(monkeypatch, tmp_path)
    stage = package["json"]["stage_summaries"][1]
    assert stage["source_observation"] == observation
    assert stage["structured_tables"]
    assert stage["profile_coverage"]["analyzed_source_files"] == package["json"]["complexity_evidence"]["files_analyzed"]
    assert not any("observed_text_sha256" in line for line in stage["evidence"])


@pytest.mark.parametrize("spanish", [False, True])
def test_actual_final_package_retains_source_tables_and_bilingual_pdf(monkeypatch, tmp_path, spanish):
    text, conformance = _final_source_profile(monkeypatch, tmp_path, spanish)
    assert [row["language"] for row in conformance["languages"]] == ["javascript-typescript", "python"]
    assert "javascript-typescript / typescript_compiler_ast" in text
    assert ("0 / 0 (no aplica)" if spanish else "0 / 0 (not applicable)") in text
    assert ("Conformidad de la complejidad de funciones — totales descriptivos combinados" if spanish
            else "Function complexity conformance — combined descriptive totals") in text
    assert ("Número de incumplimientos (CC>20)" if spanish else "CC>20 absolute violations") in text
    assert ("Número de incumplimientos (anidamiento >4)" if spanish else "Nesting>4 absolute violations") in text


@pytest.mark.parametrize("spanish", [False, True])
def test_single_language_final_profile_discloses_totals_once(monkeypatch, tmp_path, spanish):
    monkeypatch.setattr(source_fixture, "FILES", {"app.py": source_fixture.FILES["app.py"]})
    text, conformance = _final_source_profile(monkeypatch, tmp_path, spanish)
    assert [row["language"] for row in conformance["languages"]] == ["python"]
    assert ("Totales descriptivos combinados" if spanish else "Combined descriptive totals") in text
    assert ("Los totales coinciden con los de la población completa de python indicada arriba. Se muestran una sola vez."
            if spanish else "Identical to the python complete population above; values shown once.") in text


def _final_source_profile(monkeypatch, tmp_path, spanish):
    from nico.comprehensive_exact_artifact_hash_binding_v1 import _validate_exact_artifact_hashes
    from nico.source_function_conformance_v1 import KEY
    from nico.typescript_ast_complexity_v1 import install_typescript_ast_complexity_v1
    from nico.comprehensive_pdf_embedded_fonts_v1 import install_comprehensive_pdf_embedded_fonts_v1
    from nico.comprehensive_spanish_current_copy_worker_v98 import install_comprehensive_spanish_current_copy_worker_v98
    from nico.comprehensive_client_review_companion_v7 import install_comprehensive_review_companion_v7
    from nico.comprehensive_pdf_layout_polish_v1 import install_comprehensive_pdf_layout_polish_v1
    from nico.comprehensive_spanish_canonical_report_v87 import render_spanish_markdown, render_spanish_pdf
    from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts

    assert install_comprehensive_pdf_embedded_fonts_v1()["bound"] is True
    assert install_comprehensive_spanish_current_copy_worker_v98()["bound"] is True
    install_comprehensive_review_companion_v7()
    install_comprehensive_pdf_layout_polish_v1()
    install_typescript_ast_complexity_v1()
    package, observation = collected_package(monkeypatch, tmp_path, spanish=spanish)
    canonical = package["json"]
    conformance = copy.deepcopy(canonical["stage_summaries"][1][KEY])
    assert conformance["status"] == "qualified"
    retained_tables = copy.deepcopy(canonical["stage_summaries"][1]["structured_tables"])
    if spanish:
        package["markdown"] = render_spanish_markdown(canonical)
        pdf, _ = render_spanish_pdf(canonical)
        package["pdf_base64"] = base64.b64encode(pdf).decode()
    else:
        package["markdown"] = report._markdown(canonical["identity"], canonical["assessment"], canonical["stage_summaries"], package["generated_at"])
        encoded, error, _ = report._pdf(canonical["identity"], canonical["assessment"], canonical["stage_summaries"], package["generated_at"])
        assert not error
        package["pdf_base64"] = encoded
    result = rebuild_client_artifacts(package)
    _validate_exact_artifact_hashes(result)
    pdf = base64.b64decode(result["pdf_base64"], validate=True)
    entry, = [a for a in result["artifact_manifest"]["artifacts"] if a["artifact_type"] == "comprehensive_pdf"]
    assert entry["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert entry["size_bytes"] == len(pdf)
    reader = PdfReader(io.BytesIO(pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    title = "Componentes observados en el código" if spanish else "Observed source components"
    for rendered in (result["markdown"], result["html"], text):
        assert title in rendered
        assert "app.py" in rendered
        assert ("Cobertura del perfil acotado" if spanish else "Bounded profile coverage") in rendered
        assert observation["observation_sha256"] in rendered.replace("\n", "")
    assert "<table>" in result["html"] and '<th scope="col">' in result["html"]
    assert result["json"]["stage_summaries"][1]["source_observation"] == observation
    assert result["json"]["stage_summaries"][1]["structured_tables"] == retained_tables
    assert result["json"]["stage_summaries"][1][KEY] == conformance
    assert result["human_review_required"] is True
    assert result["client_delivery_allowed"] is False
    assert result["client_report_completion"]["client_pdf_page_boundary"] is None
    (tmp_path / ("source-profile-es-MX.pdf" if spanish else "source-profile-en.pdf")).write_bytes(pdf)
    (tmp_path / ("source-profile-es-MX.json" if spanish else "source-profile-en.json")).write_text(json.dumps(result["json"], ensure_ascii=False, sort_keys=True))
    text = " ".join(text.split())
    assert "python / python_ast" in text and "1 / 1 (100.0%)" in text
    assert conformance["identity"]["snapshot_commit_sha"] in text
    for en, es in (
        ("Supplied eligible source / complete observed files", "Archivos elegibles proporcionados / observados por completo"),
        ("Partial observed / missing / unsupported files", "Archivos observados parcialmente / faltantes / no compatibles"),
        ("Functions (enumerated; measured: CC, NESTING, LOC)", "Funciones enumeradas / medidas (CC, anidamiento, LOC)"),
        ("Missing functions (CC, NESTING, LOC)", "Funciones sin medición de CC, anidamiento y LOC"),
        ("Exact source SHA", "SHA exacto del código fuente"),
        ("Function complexity conformance — CC<=20", "Conformidad de la complejidad de funciones — CC<=20"),
        ("Nesting<=4 conformance (separate marginal)", "Conformidad del anidamiento <=4 (medida marginal separada)"),
    ):
        assert (es if spanish else en) in text
        assert (en if spanish else es) not in text
    return text, conformance


def test_source_table_cells_are_escaped_and_machine_facts_are_not_translated():
    from nico.comprehensive_spanish_canonical_report_v87 import _localize_tree
    stage = {"structured_tables": [{"title": "Observed source components", "columns": ["Source"],
                                    "rows": [["<script>alert(1)</script>|á.py"]]}],
             "source_observation": {"source": "Not assessed/file.py", "observation_sha256": "a" * 64}}
    assert _localize_tree(stage, path=("stage_summaries",)) == stage
    markdown = "\n".join(report._source_markdown(stage, spanish=True))
    html = report._semantic_html(markdown, "Prueba")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert '<th scope="col">Fuente</th>' in html


def test_measurement_copy_requires_an_authored_position_and_exact_value():
    language = "javascript-typescript"
    note = f"Identical to the {language} complete population above; values shown once."
    caption = "Combined descriptive totals"
    stage = {"structured_tables": [
        {"title": f"Complete observed population: {language} / typescript_compiler_ast",
         "columns": ["Measure", "Value"], "literal_value_labels": ["Supplied"],
         "rows": [[caption, note], [caption, note + " Client note."], ["Supplied", note],
                  ["Supplied", "0 / 0 (not applicable)"], ["Files", 2]]},
        {"title": "Observed source components", "columns": ["Source", "Target"],
         "rows": [["Status", "Files"], [caption, "Exact source SHA"]]},
        {"title": "Client notes", "columns": ["Measure", "Value"], "rows": [["Status", "Files"]]},
    ]}
    original = copy.deepcopy(stage)
    text = "\n".join(report._source_markdown(stage, spanish=True))
    assert "Totales descriptivos combinados | Los totales coinciden con los de la población completa de javascript-typescript" in text
    assert f"| Totales descriptivos combinados | {note} Client note. |" in text
    assert f"| Supplied | {note} |" in text and "| Supplied | 0 / 0 (not applicable) |" in text
    assert "| Archivos | 2 |" in text and text.count("| Status | Files |") == 2
    assert f"| {caption} | Exact source SHA |" in text
    assert stage == original


def test_shared_source_projection_is_complete_in_both_stage_orders(monkeypatch, tmp_path):
    package, _ = collected_package(monkeypatch, tmp_path)
    stages = package["json"]["stage_summaries"]
    forward = report._source_presentation_stages(stages)
    reverse = report._source_presentation_stages(reversed(stages))
    assert forward == reverse
    assert len(forward) == 1
    assert forward[0]["profile_coverage"]
    assert forward[0]["structured_tables"][:3] == stages[1]["structured_tables"][:3]
    assert any(table["title"] in {"Function measurement scope", "Function measurement availability"}
               for table in forward[0]["structured_tables"])
