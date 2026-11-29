"""Private requester workflow rehearsal. Start with uvicorn scripts.requester_pilot:create_app --factory --no-access-log."""
from base64 import b64encode
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import os

from fastapi import FastAPI
from reportlab.pdfgen.canvas import Canvas
from starlette.responses import Response

from nico.candidate_phase1_workload_refinement_v1 import refine_candidate_review_workload
from nico.client_finding_remediation_register_v5 import build_finding_remediation_register
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
from nico.comprehensive_native_providers_v5 import build_canonical_scanner_finding_register
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate.download_binding import Principal
from nico.self_serve_candidate.issuer_policy import _NATIVE_ISSUER, current_native_policy
from nico.self_serve_candidate.report_store import RequesterReportStore
from nico.self_serve_candidate.runtime_mount import install_requester_prefill

_PILOT = "nico_requester_pilot"
_TABLES = (
    "nico_comprehensive_runs", "nico_comprehensive_final_report_jobs",
    "nico_comprehensive_review_history_commitments", "nico_comprehensive_browser_projections",
    "nico_comprehensive_intake_reservations", "nico_self_serve_requester_prefill",
    "nico_self_serve_oauth_pending", "nico_self_serve_retained_editions", "nico_self_serve_report_grants",
)


class _IsolatedPilotDatabase:
    def __init__(self):
        from psycopg.conninfo import conninfo_to_dict

        # No production URL fallback. Validate the actual session, including role and
        # schema privileges, before any unqualified application query is executed.
        settings = conninfo_to_dict(os.environ["NICO_REQUESTER_PILOT_DATABASE_URL"])
        if (settings.get("user") != _PILOT or settings.get("dbname") != _PILOT
                or "options" in settings or "service" in settings):
            raise ValueError("isolated_requester_pilot_database_required")

        self._settings = settings
        # Only durable regular tables in the dedicated schema qualify. The runtime
        # role cannot create, replace or alter them. Provisioning is a separate step.
        with closing(self()) as connection, connection.cursor() as cur:
            cur.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                           WHERE n.nspname=%s AND c.relkind='r' AND c.relpersistence='p'
                             AND c.relowner <> (SELECT oid FROM pg_roles WHERE rolname=current_user)
                             AND NOT has_table_privilege(c.oid, 'TRUNCATE,TRIGGER,REFERENCES')
                             AND NOT EXISTS (
                                 SELECT 1 FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) AS p(privilege)
                                 WHERE NOT has_table_privilege(c.oid, p.privilege))
                             AND c.relname=ANY(%s)""", (_PILOT, list(_TABLES)))
            if {row[0] for row in cur.fetchall()} != set(_TABLES):
                raise ValueError("durable_requester_pilot_tables_required")

    def __call__(self):
        import psycopg

        connection = psycopg.connect(**self._settings, options="-c search_path=pg_catalog,nico_requester_pilot")
        try:
            with connection.cursor() as cur:
                cur.execute("""SELECT current_database(), current_user, session_user, current_schemas(false),
                    NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls),
                    NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid),
                    NOT has_database_privilege(current_database(), 'CREATE'),
                    NOT has_database_privilege(current_database(), 'TEMP'),
                    NOT has_schema_privilege(%s, 'CREATE'),
                    NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname <> %s
                                AND nspname NOT IN ('pg_catalog','information_schema')
                                AND has_schema_privilege(oid, 'USAGE'))
                    FROM pg_roles r WHERE rolname=current_user""", (_PILOT, _PILOT))
                expected = (_PILOT, _PILOT, _PILOT, ["pg_catalog", _PILOT], True, True, True, True, True, True)
                if cur.fetchone() != expected:
                    raise ValueError("isolated_requester_pilot_database_required")
            # The report store starts its own repeatable-read transaction.
            connection.rollback()
            return connection
        except BaseException:
            connection.close()
            raise


def _fixture_package(identity, created_at):
    """The source is a generated, inert workflow fixture, with no claims about repository contents."""
    language = identity["report_language"]
    title, note = (("Prueba sintética de NICO", "No se evaluó el repositorio.") if language == "es-MX"
                   else ("NICO synthetic workflow test", "No repository assessment was performed."))
    output = BytesIO()
    canvas = Canvas(output, invariant=1)
    canvas.setTitle(title)
    canvas.drawString(60, 720, title)
    canvas.drawString(60, 685, note)
    canvas.drawString(60, 650, identity["run_id"])
    canvas.save()
    pdf = output.getvalue()
    report_id = "requester-pilot-" + identity["run_id"]
    # Measure the fixture's explicit empty populations using the ordinary NICO
    # register builders. It has no scanner executions or repository findings.
    scanner = build_canonical_scanner_finding_register({"scanner_results": []}, identity["commit_sha"])
    document = {
        "requester_pilot_fixture": True, "identity": dict(identity), "report_id": report_id,
        "report_language": language, "generated_at": created_at.replace("+00:00", "Z"),
        "scanner_execution_records": [], "canonical_findings": [],
        "assessment": {"canonical_scanner_finding_register": refine_candidate_review_workload(scanner)},
        "stage_summaries": [
            {"stage_id": stage, "status": "not_executed", "summary": note, "requester_pilot_fixture": True}
            for stage in ("dependency_security_static_analysis", "risk_reduction_and_executive_briefing")
        ],
    }
    document["client_finding_remediation_register"] = build_finding_remediation_register(document)
    markdown = title + "\n\n" + note
    html = f'<h1>{title}</h1><p>{note}</p>'
    return {"report_id": report_id, "json": document, "canonical_truth_sha256": canonical_sha256(document),
            "markdown": markdown, "markdown_sha256": sha256(markdown.encode()).hexdigest(),
            "html": html, "html_sha256": sha256(html.encode()).hexdigest(),
            "pdf_base64": b64encode(pdf).decode("ascii"), "pdf_sha256": sha256(pdf).hexdigest()}


class _PilotRunService(ComprehensiveRunService):
    def load(self, run_id):
        # The ordinary status path can restart a detached final-report job. A
        # private pilot reads the persisted fixture and never invokes that job.
        return self.load_read_only(run_id)

    def resume(self, *args, **kwargs):
        raise RuntimeError("live_assessment_unavailable_in_requester_pilot")


class InertPilotController(ComprehensiveApiController):
    def __init__(self, store, policy):
        # No repository acquisition, scanner, final report, or general execution provider is installed.
        super().__init__(_PilotRunService(store, {}))
        self._reports = RequesterReportStore(store._connection_factory, dialect=store._dialect, pilot=True)
        self._pilot_scope = policy

    def continue_run(self, run_id, payload, *, browser_projection=False):
        if payload:
            raise ValueError("requester_pilot_accepts_no_job_inputs")
        policy = self._pilot_scope
        run = self._reports.bound_run(run_id, Principal("https://github.com", str(policy.recipient_actor_id)))
        record = self._service.load_read_only(run_id)
        if (run.integrity != record["integrity_sha256"] or run.revision != record["revision"]
                or not policy.allows_pinned_request(run.actor_id, run.scope, run.commit)):
            raise ValueError("requester_pilot_binding_changed")
        if run.terminal:
            return
        if run.status not in ("ready", "running") or any(
                result.get("requester_pilot_fixture") is not True for result in record["stage_results"].values()):
            raise ValueError("requester_pilot_fixture_required")
        for stage in COMPREHENSIVE_STAGES[len(record["completed_stages"]):]:
            result = {"status": "complete", "requester_pilot_fixture": True,
                      "summary": "Synthetic workflow test. No repository assessment was performed."}
            if stage == FINAL_REPORT_STAGE_ID:
                package = _fixture_package(record["identity"], record["created_at"])
                result.update(report_package=package, assessment=package["json"]["assessment"])
            updated = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
            if not policy.allows_pinned_request(run.actor_id, run.scope, run.commit):
                raise ValueError("requester_pilot_binding_changed")
            record = self._service._store.save(updated, expected_revision=record["revision"])


class _PrivatePilotRoutes:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            prefix = "/internal/requester-pilot/self-serve/"
            if path.startswith(prefix):
                path = "/requester/self-serve/" + path[len(prefix):]
                scope = {**scope, "path": path, "raw_path": path.encode("utf-8")}
            elif not (scope.get("nico.requester_issuer") is _NATIVE_ISSUER
                      and path.startswith("/internal/requester-reports/")):
                return await Response(status_code=404, headers={"Cache-Control": "private, no-store"})(scope, receive, send)
        return await self.app(scope, receive, send)


def create_app():
    """Verify preprovisioned pilot storage and mount only the existing scoped requester endpoints."""
    policy = current_native_policy(pilot=True)
    if os.getenv("NICO_REQUESTER_PILOT_ONLY") != "1" or policy is None:
        raise RuntimeError("requester_pilot_not_configured")
    try:
        connect = _IsolatedPilotDatabase()
    except Exception:
        # Database diagnostics may contain connection details; never echo them.
        raise RuntimeError("requester_pilot_storage_unavailable") from None
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store = ComprehensiveRunStore(connect, dialect="postgres")
    app.state.comprehensive_api_controller = InertPilotController(store, policy)
    # Install the standard explicit-SHA admission path without mounting or
    # initializing the general assessment API and its execution providers.
    from nico.runtime_deployment_commit_resolution import _install_durable_explicit_sha_intake
    _install_durable_explicit_sha_intake()
    if not install_requester_prefill(app, pilot=True) or app.state.requester_pilot_scope != policy:
        raise RuntimeError("requester_pilot_mount_unavailable")
    app.add_middleware(_PrivatePilotRoutes)
    return app
