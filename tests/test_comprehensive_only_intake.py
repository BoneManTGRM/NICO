"""Production boundaries, without starting an assessment or reaching storage."""
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient


def test_production_rejects_retired_starts_even_for_specialists(monkeypatch):
    from nico.api.specialist_ship_ready_bootstrap import app
    monkeypatch.setenv("NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "local-retirement-test")
    client = TestClient(app)
    assert client.post("/assessment/github").status_code == 401
    client.headers["X-NICO-Admin-Token"] = "local-retirement-test"
    for path in (
        "/assessment/github", "/assessment/express-run", "/assessment/mid",
        "/assessment/mid-run", "/assessment/full-run", "/assessment/mid-run/id/status",
        "/assessment/mid-run/id/report/draft", "/assessment/mid-run/id/approval/request",
        "/assessment/full-run/id/status", "/operations/recovery/assessment/midrun_id/resume",
        "/operations/final-review/Express/id/approve", "/service-catalog/easy-mode/intake",
        "/service-catalog/intake-readiness",
    ):
        for locale in ("en", "es-MX"):
            # Malformed input would be 422 if it reached model validation.
            response = client.post(path, content=b"{", headers={"Accept-Language": locale})
            assert response.status_code == 410, path
    assert client.get("/service-catalog").status_code == 410
    assert client.post("/assessment/comprehensive-intake", content=b"{").status_code == 422


def test_both_locales_share_only_comprehensive_intake():
    web = Path(__file__).resolve().parents[1] / "apps/web"
    subprocess.run(["node", "-e", """
const assert = require('node:assert/strict');
(async () => {
  const redirects = await require('./next.config.js').redirects();
  for (const prefix of ['', '/es']) {
    for (const entry of ['services','easy','guided-workflow','start-job','scanner-workflow',
                         'refresh-full-evidence','mid-assessment','full-run']) {
      const targets = redirects.filter(r => r.source === prefix + '/' + entry);
      assert.deepEqual(targets.map(r => r.destination), [prefix + '/assessment']);
    }
  }
})().catch(() => process.exit(1));
"""], cwd=web, check=True)
    for prefix in ("", "es/"):
        assert "AssessmentPage" in (web / f"app/{prefix}assessment/page.tsx").read_text()
        assert "RequesterAssessmentEntry" in (web / f"app/{prefix}requester/assessment/page.tsx").read_text()
    hook = (web / "app/assessment/useAssessmentRun.ts").read_text()
    assert 'const service: Service = "comprehensive"' in hook
    assert 'url.searchParams.set("tier", "comprehensive")' in hook
