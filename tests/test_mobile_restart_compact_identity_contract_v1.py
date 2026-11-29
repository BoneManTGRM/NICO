from __future__ import annotations

from pathlib import Path
from types import ModuleType
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROOF = (ROOT / "scripts/mobile_restart_live_acceptance_v1.py").read_text(encoding="utf-8")


def test_mobile_proof_reads_the_actual_compact_identity_dom() -> None:
    assert "querySelectorAll('article, details p')" in PROOF
    assert "const identityRows" in PROOF
    assert "const row = identityRows.find" in PROOF
    assert "row?.querySelector('code')" in PROOF


def test_mobile_proof_accepts_current_internal_review_vocabulary() -> None:
    assert "'Internal review', 'Expert review'" in PROOF
    assert "'Revisión interna', 'Revisión experta'" in PROOF


@pytest.mark.parametrize("phase,review", [
    ("Review draft ready · Approval pending", "Internal review required"),
    ("Borrador listo para revisión · Aprobación pendiente", "Revisión interna requerida"),
])
def test_rendered_draft_requires_matching_report_review_identity_and_controls(monkeypatch, phase, review):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    sync_api = ModuleType("playwright.sync_api")
    sync_api.Browser = sync_api.Page = object
    sync_api.sync_playwright = lambda: None
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)
    from mobile_restart_live_acceptance_v1 import _terminal_ui_ready

    run_id, commit = "comprun_ui", "a" * 40
    state = dict(run_id=run_id, commit_sha=commit, phase=phase, report=phase, review=review,
                 report_actions_present="true", report_actions_visible="true",
                 markdown_enabled="true", pdf_enabled="true", score="83")
    assert _terminal_ui_ready(state, run_id, commit)
    for mismatch in (
        {"phase": review}, {"report": "Complete"}, {"review": "Approved"},
        {"run_id": "other"}, {"commit_sha": "b" * 40}, {"pdf_enabled": "false"},
        {"markdown_enabled": "false"}, {"report_actions_visible": "false"}, {"score": ""},
    ):
        assert not _terminal_ui_ready({**state, **mismatch}, run_id, commit)


def test_proof_does_not_fall_back_to_url_identity_as_ui_evidence() -> None:
    wait_body = PROOF.split("def _wait_for_same_run_ui", 1)[1].split("def _wait_for_terminal", 1)[0]
    assert 'last.get("run_id") == run_id' in wait_body
    assert 'page_url' not in wait_body
