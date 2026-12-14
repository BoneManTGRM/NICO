"""Exercise automated issuance with owned synthetic receipt projections."""
import asyncio
from copy import deepcopy
from hashlib import sha256

import pytest

from nico.assessment_worker_receipts import canonical_bytes
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
from nico import native_automated_issuance as issuance
from nico.native_automated_issuance import native_evidence_allows_issuance
from nico.self_serve_candidate.download_binding import DownloadUnavailable, Edition, private_download
from nico.self_serve_candidate.issuer_worker import native_issuer_client, reconcile_requester_reports
from tests import test_self_serve_report_issuance as requester
from tests.test_cpp_native_test_binding import config, discovery, proof, validate_evidence


def _digest(value):
    return sha256(canonical_bytes(value)).hexdigest()


def _native_row(identity):
    # The compiler and JUnit summaries are synthetic; binary replay uses the
    # owned native-test controller fixture and its normal evidence validator.
    required = ["integration", "unit"]
    counts = dict(required=required, executed=required, passed=required, skipped=[])
    results = []
    for kind in ("address", "undefined"):
        replay = validate_evidence(proof(group=kind), discovery(group=kind), config(), kind)
        results.append(dict(counts, kind=kind, state="complete", binary_replay=replay,
                            binary_instrumentation_verified=True, ctest_exit_code=0,
                            junit_sha256=_digest(kind + " junit"), compilation_database_sha256=_digest(kind)))
    scope = dict(schema="nico.cpp-ctest-sanitizer-summary.v1", complete=True, error=None,
                 sanitizers_not_executed=[], sanitizers=results)
    digests = {kind: _digest(kind) for kind in ("compiler", "static", "baseline", "runtime")}
    database = _digest("compilation database")
    scan_id, receipt, profile = "owned-scan", _digest("worker receipt"), "cpp-configure-first-v2"
    binding = dict(run_id=identity["run_id"], scan_id=scan_id, revision=identity["commit_sha"],
                   repository_id=identity["repository"], project_id=identity["project_id"],
                   customer_id=identity["customer_id"])
    artifacts = {f"project-{kind}-evidence": {"key": f"project-{kind}-evidence", "sha256": digest,
                                          "storage_backend": "postgres", "artifact_id": "scanartifact_" + digest}
                 for kind, digest in digests.items()}
    for key in ("project-generated-context", "project-static-environment", "project-compilation-database"):
        value = database if key == "project-compilation-database" else _digest(key)
        artifacts[key] = {"key": key, "sha256": value, "storage_backend": "postgres", "artifact_id": "scanartifact_" + value}
    projection = {f"{kind}_native_sha256": digest for kind, digest in digests.items()}
    projection["compilation_database_sha256"] = database
    projection["finding_population_sha256"] = _digest([])
    return dict(
        **{key: identity[key] for key in ("run_id", "commit_sha", "repository", "project_id", "customer_id")},
        scanner_name="cppcheck", tool="cppcheck", status="completed", completed=True, verified_complete=True,
        scanner_tool_version="2.17.1", findings=[], finding_count=0, canonical_findings_projected=True,
        verified_for_this_report=True, execution_observed_for_this_report=True, current_run=True,
        exact_commit_match=True, raw_artifact_retention_complete=True, raw_artifact_sha256=receipt, scan_id=scan_id,
        cppcheck_source_coverage=dict(repository_build_executed=True, all_repository_configurations_analyzed=True,
            required_context_count=2, analyzed_context_count=2, required_contexts_sha256=_digest(["unit", "integration"]),
            analyzed_contexts_sha256=_digest(["unit", "integration"]), population_sha256=_digest("project inputs")),
        worker_provenance=dict(identity=binding, profile=profile, receipt_sha256=receipt,
                               native_artifacts=artifacts, canonical_projection=projection),
        cpp_build_evidence=dict(profile=profile, compiled=True, tests_executed=True, tests_passed=True,
            compilation_database_sha256=database, configured_invocations=2, tests_discovered_count=2,
            tests_executed_count=2, tests_passed_count=2, tests_skipped_count=0,
            baseline_native_evidence=dict(counts, collection_complete=True, tests_passed=True, failed=[],
                native_exit_code=0, junit_sha256=_digest("baseline junit"), ctest_log_sha256=_digest("baseline log"),
                native_evidence_sha256=digests["baseline"]),
            runtime_complete=True, runtime_scope=scope, runtime_summary_sha256=_digest(scope)),
    )


@pytest.mark.parametrize("defect", [
    "compiler", "static", "baseline", "runtime", "database", "environment", "other_commit", "other_run", "different_report", "spurious_zero", "missing_population",
    "missing_asan", "incomplete_ubsan", "failed_replay", "unbound_replay", "failed_baseline", "uncompiled_target", "partial_population",
])
def test_incomplete_retained_or_localized_evidence_blocks_issuance(defect, monkeypatch):
    # Exercise projection validation separately from the mandatory independent
    # worker-store read. A complete-looking projection alone is covered below.
    monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, canonical=None: True)
    identity = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                    project_id="project", customer_id="customer")
    row = _native_row(identity)
    canonical = {"identity": identity, "scanner_execution_records": [row]}
    stage = {"scanner_execution_records": [row]}
    record = {"identity": identity, "stage_results": {**requester.owned_source_stages(identity["commit_sha"]),
                                                      "dependency_security_static_analysis": stage}}
    assert native_evidence_allows_issuance(record, canonical)
    build, provenance = row["cpp_build_evidence"], row["worker_provenance"]
    scope = build["runtime_scope"]
    if defect in ("compiler", "static", "baseline", "runtime"):
        del provenance["native_artifacts"][f"project-{defect}-evidence"]
    elif defect == "database":
        provenance["native_artifacts"]["project-compilation-database"]["sha256"] = _digest("other db")
    elif defect == "environment":
        del provenance["native_artifacts"]["project-static-environment"]
    elif defect == "spurious_zero":
        provenance["canonical_projection"]["finding_population_sha256"] = _digest([{"rule_id": "owned"}])
    elif defect == "missing_population":
        del row["findings"]
    elif defect == "other_commit":
        provenance["identity"]["revision"] = "b" * 40
    elif defect == "other_run":
        provenance["identity"]["run_id"] = "other-run"
    elif defect == "different_report":
        stage["scanner_execution_records"] = [deepcopy(row)]
        provenance["receipt_sha256"] = row["raw_artifact_sha256"] = _digest("another receipt")
    elif defect == "missing_asan":
        scope["sanitizers"].pop(0)
    elif defect == "incomplete_ubsan":
        del scope["sanitizers"][1]["binary_replay"]
    elif defect == "failed_replay":
        scope["sanitizers"][0]["binary_replay"]["native_outcomes"][0]["exit_code"] = 7
    elif defect == "unbound_replay":
        scope["sanitizers"][0]["binary_replay"]["native_outcomes"][0]["binary_bound"] = False
    elif defect == "failed_baseline":
        build["baseline_native_evidence"]["native_exit_code"] = 8
    elif defect == "uncompiled_target":
        row["cppcheck_source_coverage"]["analyzed_contexts_sha256"] = _digest(["unit"])
    else:
        scope["sanitizers"][1]["required"] = ["unit"]
    build["runtime_summary_sha256"] = _digest(scope)
    assert not native_evidence_allows_issuance(record, canonical)


def test_report_cannot_claim_new_replay_contract_for_an_existing_baseline_job(monkeypatch):
    from dataclasses import asdict
    from unittest.mock import Mock
    from nico.assessment_worker_jobs import JobIdentity, WorkerJobs
    from nico.storage import PostgresAdapter, STORE
    from tests.test_cpp_configure_first_contract import contract

    plan = contract()
    identity = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                    project_id="project", customer_id="customer")
    row = _native_row(identity)
    source = JobIdentity("customer", "project", "owned-run", "owned-scan", "owned/control",
                         identity["commit_sha"], _digest(plan), "b" * 40)
    provenance = row["worker_provenance"]
    provenance.update(identity=asdict(source), job_id=source.job_id, contract_sha256=source.contract_sha256,
                      configuration_sha256=_digest(plan["configuration"]), image_digest=plan["image_digest"],
                      release_revision=source.release_revision)
    job = dict(status="completed", receipt_sha256=row["raw_artifact_sha256"],
               native_artifacts=provenance["native_artifacts"], contract=plan)
    adapter = Mock(spec=PostgresAdapter)
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.setattr(WorkerJobs, "get", lambda jobs, identity: job if identity == source else None)
    assert issuance._qualified(row, {"identity": identity}, identity)
    assert not issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"])
    adapter.get.assert_not_called()



@pytest.mark.parametrize(("defect", "target"), [
    ("missing", "compiler"), ("missing", "baseline"), ("missing", "runtime"),
    ("missing", "receipt"), ("changed_bytes", "runtime"), ("other_run", "compiler"),
])
def test_persisted_worker_evidence_is_read_again_before_issuance(tmp_path, monkeypatch, defect, target):
    from dataclasses import asdict
    import gzip
    import sqlite3
    from unittest.mock import Mock
    from nico import scanner_raw_artifact_storage_v1 as storage
    from nico.assessment_worker_jobs import JobIdentity, WorkerJobs
    from nico.storage import PostgresAdapter, STORE
    from tests.test_cpp_configure_first_contract import owned_ctest_contract

    plan = owned_ctest_contract()
    scope = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                 project_id="project", customer_id="customer")
    row = _native_row(scope)
    source = JobIdentity("customer", "project", "owned-run", "owned-scan", "owned/control",
                         scope["commit_sha"], _digest(plan), "b" * 40)
    db = storage.ScannerArtifactStore(lambda: sqlite3.connect(tmp_path / "evidence.sqlite"), dialect="sqlite")
    db.ensure_schema()
    monkeypatch.setattr(storage, "_default_store", lambda: db)
    artifacts = row["worker_provenance"]["native_artifacts"]
    ids = {}
    values = {"cppcheck": "worker receipt", "project-compilation-database": "compilation database",
              "project-generated-context": "project-generated-context", "project-static-environment": "project-static-environment",
              **{f"project-{kind}-evidence": kind for kind in ("compiler", "static", "baseline", "runtime")}}
    for key, value in values.items():
        raw = canonical_bytes(value)
        kind = "receipt" if key == "cppcheck" else value
        compressed = gzip.compress(raw, mtime=0)
        name = "cppcheck" if kind == "receipt" else "cppcheck:" + key
        binding = dict(scope, scan_id=source.scan_id, scanner_name=name)
        digest = sha256(raw).hexdigest()
        ids[kind] = db.put(binding, compressed, digest)
        ref = dict(artifact_id=ids[kind], storage_backend="postgres", sha256=digest,
                   gzip_sha256=sha256(compressed).hexdigest(), gzip_bytes=len(compressed), retained_bytes=len(raw))
        if kind == "receipt":
            row["raw_artifact"] = ref
        else:
            artifacts[key] = dict(ref, key=key)
    row["worker_provenance"].update(identity=asdict(source), job_id=source.job_id, contract_sha256=source.contract_sha256,
                                    configuration_sha256=_digest(plan["configuration"]), image_digest=plan["image_digest"],
                                    release_revision=source.release_revision)
    job = dict(status="completed", receipt_sha256=row["raw_artifact_sha256"], native_artifacts=artifacts, contract=plan)
    adapter = Mock(spec=PostgresAdapter)
    adapter.get.return_value = dict(worker_job_id=source.job_id, actual_commit_sha=source.revision,
                                    receipt_sha256=job["receipt_sha256"], scanner_results=[row])
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.setattr(WorkerJobs, "get", lambda jobs, identity: job if identity == source else None)
    compact, = compact_scanner_records(dict(scan_id=source.scan_id, scanner_results=[row]), commit_sha=source.revision)
    assert "canonical_findings_projected" not in compact and compact["raw_findings_embedded"] is False
    stage = dict(scanner_execution_records=[compact])
    record = {"identity": scope, "stage_results": {**requester.owned_source_stages(source.revision, paths=["source.c"]),
                                                   "dependency_security_static_analysis": stage}}
    canonical = {"identity": scope, "scanner_execution_records": [deepcopy(compact)]}
    assert native_evidence_allows_issuance(record, canonical)
    # A Cppcheck observation cannot disappear when the report retains only counts.
    row["findings"].append({"rule_id": "owned_control"})
    assert not native_evidence_allows_issuance(record, canonical)
    row["findings"].clear()
    assert issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"])
    assert not issuance._confirmed_worker_result(row, "e" * 40)
    for field in ("image_digest", "configuration_sha256", "contract_sha256", "release_revision"):
        mismatch = deepcopy(row)
        mismatch["worker_provenance"][field] = "e" * 64
        assert not issuance._confirmed_worker_result(mismatch, plan["configuration"]["expected_tree_sha"])
    mismatch = deepcopy(row)
    mismatch["scanner_tool_version"] = "another tool version"
    assert not issuance._confirmed_worker_result(mismatch, plan["configuration"]["expected_tree_sha"])
    with db.connect() as conn:
        if defect == "missing":
            conn.execute("DELETE FROM scanner_raw_artifacts WHERE artifact_id=?", (ids[target],))
        elif defect == "changed_bytes":
            conn.execute("UPDATE scanner_raw_artifacts SET gzip_blob=zeroblob(length(gzip_blob)) WHERE artifact_id=?",
                         (ids[target],))
        else:
            conn.execute("UPDATE scanner_raw_artifacts SET run_id='other-run' WHERE artifact_id=?", (ids[target],))
    assert not issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"])


@pytest.mark.parametrize(("paths", "allowed"), [
    (["src/site.ts", "pyproject.toml"], True),
    (["src/site.ts", "native/helper.c"], False),
    (["docs/archive/sample.cpp"], False),
    (["CMakeLists.txt", "src/custom"], False),
])
def test_ordinary_and_mixed_sources_with_no_native_scanner_record(paths, allowed):
    identity = {"commit_sha": "a" * 40}
    record = {"identity": identity, "stage_results": requester.owned_source_stages(identity["commit_sha"], paths=paths)}
    assert native_evidence_allows_issuance(record, {"identity": identity}) is allowed


@pytest.mark.parametrize("defect", ["missing", "stale_commit", "stale_tree", "checksum", "partial", "unbound_snapshot"])
def test_missing_or_stale_native_scope_cannot_default_to_ordinary(defect):
    identity = {"commit_sha": "a" * 40}
    stages = requester.owned_source_stages(identity["commit_sha"])
    manifest = stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"]
    if defect == "missing":
        del stages["repository_and_delivery_evidence"]
    elif defect == "stale_commit":
        manifest["snapshot_commit_sha"] = "e" * 40
    elif defect == "stale_tree":
        manifest["snapshot_tree_sha"] = "e" * 40
    elif defect == "checksum":
        manifest["manifest_sha256"] = "0" * 64
    elif defect == "partial":
        manifest["inventory_complete"] = False
    else:
        stages["immutable_repository_snapshot"]["snapshot"]["exact_commit_verified"] = False
    if defect in ("stale_commit", "stale_tree", "partial"):
        manifest["manifest_sha256"] = _digest({k: v for k, v in manifest.items() if k != "manifest_sha256"})
    assert not native_evidence_allows_issuance({"identity": identity, "stage_results": stages}, {"identity": identity})


def _native_issuer_fixture(language, variant, monkeypatch, tmp_path):
    from scripts.owned_requester_cpp_source import FIXTURES

    worker_confirmed = variant is not None
    if worker_confirmed:
        # Receipt/storage binding has its own real artifact-store regression above.
        monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, canonical=None: tree == "b" * 40)
    original_package = requester._package
    original_record = requester.eligible_requester_record
    original_apply = requester.apply_comprehensive_stage_result

    def source_record(identity, report_id):
        if worker_confirmed:
            # Keep the fixture reservation and both report projections on this pin.
            identity["commit_sha"] = FIXTURES[variant].commit
        identity = dict(identity, report_language=language)
        raw = _native_row(identity)
        row, = compact_scanner_records(
            dict(scan_id=raw["scan_id"], scanner_results=[raw],
                 finding_summary={"by_tool": {"cppcheck": {"raw": raw["finding_count"]}}}),
            commit_sha=identity["commit_sha"],
        )

        def package(locale):
            value = original_package(locale)
            value["json"]["scanner_execution_records"] = [deepcopy(row)]
            return value

        def apply(record, *, stage_id, result):
            if stage_id == "dependency_security_static_analysis":
                result = dict(result, scanner_execution_records=[row])
            return original_apply(record, stage_id=stage_id, result=result)

        with monkeypatch.context() as setup:
            setup.setattr(requester, "_package", package)
            setup.setattr(requester, "apply_comprehensive_stage_result", apply)
            return original_record(identity, report_id)

    monkeypatch.setattr(requester, "eligible_requester_record", source_record)
    app, store, record, _, _, _, recipient = requester.issuer_fixture(tmp_path, monkeypatch, automatic=True)
    policy = requester._enable_issuer(tmp_path, monkeypatch, record)

    return app, store, record, recipient, policy


@pytest.mark.parametrize("retry", [False, True])
def test_wrong_localized_native_score_with_correct_source_seal_blocks_both(tmp_path, monkeypatch, retry):
    import sqlite3

    from nico import v2_dark_branded_cover as cover

    app, store, record, recipient, policy = _native_issuer_fixture("en", "mixed", monkeypatch, tmp_path)
    render = cover._score_pair
    observed = []

    def stale(assessment, *, spanish):
        scores = render(assessment, spanish=spanish)
        observed.append((spanish, scores))
        return scores[::-1] if spanish else scores

    # Only the printed cover changes. JSON, review gates, and source PDF
    # digest still agree with the localized renderer's output.
    monkeypatch.setattr(cover, "_score_pair", stale)
    if retry:
        # Simulate a prior issuer that checked the source seal only. Restore
        # every current gate before the real retry reads the saved pair.
        module = requester.report_issuance
        payload = dict(expected_artifact_identity=module.review_artifact_identity(record),
                       automated_authorization_confirmed=True, automated_disclosure_confirmed=True,
                       exact_artifact_confirmed=True)
        with monkeypatch.context() as old:
            old.setattr(module, "_native_cover_scores", lambda *args: None)
            editions = module._sealed_pair(record, payload)
        store.prepare_pair(record=record, recipient=recipient, editions=editions,
                           policy=requester.IssuerPolicy.model_validate(policy))
        monkeypatch.setattr(cover, "_score_pair", render)

    async def sweep():
        async with native_issuer_client(app) as client:
            return await reconcile_requester_reports(client, policy=policy)

    result = asyncio.run(sweep())
    assert (True, ("84/100", "82/100")) in observed
    assert result["blocked"] == 1 and result["activated"] == 0
    assert store.available_locales(store.bound_run(record["identity"]["run_id"], recipient)) == []
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        assert db.execute("SELECT state FROM nico_self_serve_report_grants").fetchall() == (
            [("prepared",)] if retry else []
        )
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (2 if retry else 0,)


@pytest.mark.parametrize("field", ["technical_score", "canonical_evidence_adjusted_score"])
def test_native_scores_require_independent_canonical_values_including_zero(field):
    from nico.self_serve_candidate.report_issuance import _native_cover_scores

    commit = "a" * 40
    record = {"identity": {"commit_sha": commit}, "stage_results": requester.owned_source_stages(commit, paths=["src.c"])}
    scores = {"technical_score": 0, "canonical_evidence_adjusted_score": 0}
    assert _native_cover_scores(record, {"assessment": scores}) == (0, 0)
    del scores[field]
    with pytest.raises(ValueError, match="native_report_scores_unverified"):
        _native_cover_scores(record, {"assessment": scores})
    for invalid in (None, False, -1, 101, "0", float("nan")):
        with pytest.raises(ValueError, match="native_report_scores_unverified"):
            _native_cover_scores(record, {"assessment": {**scores, field: invalid}})


@pytest.mark.parametrize(("locale", "footer", "blocked", "authorized"), [
    ("en", "NICO | exact-artifact review package | automated final",
     "Client delivery: Blocked", "Requester delivery: Authorized"),
    ("es-MX", "NICO | paquete de revisión del artefacto exacto | informe automatizado final",
     "Entrega al cliente: Bloqueada", "Entrega al solicitante: Autorizada"),
])
def test_partially_finalized_native_sheet_still_has_a_stale_status(locale, footer, blocked, authorized):
    from nico.self_serve_candidate.native_finality import native_page_labels

    # An already-updated footer cannot hide an old delivery status. Neither
    # a cited sentence nor the label on a different page is a lifecycle field.
    assert native_page_labels({footer, blocked}, locale) == {blocked: authorized}
    assert not native_page_labels({footer, "Example: " + blocked}, locale)
    assert not native_page_labels({blocked}, locale)
    assert not native_page_labels({footer, authorized}, locale)


def test_old_native_edition_is_not_eligible_for_new_activation(monkeypatch, tmp_path):
    from nico.comprehensive_automated_delivery_v1 import _prepare_automated_delivery_pdf
    from nico.self_serve_candidate import native_finality
    from nico.self_serve_candidate.issuer_worker import _Ineligible, _verify_certificate

    _, _, record, _, _ = _native_issuer_fixture("en", "c-only", monkeypatch, tmp_path)
    identity = requester.report_issuance.review_artifact_identity(record)
    with monkeypatch.context() as old:
        old.setattr(native_finality, "native_page_labels", lambda *_: {})
        legacy = _prepare_automated_delivery_pdf(record, expected_artifact_identity=identity, native_requester=True)
    scope = {key: record["identity"][key] for key in ("run_id", "commit_sha", "repository")}
    binding = dict(**scope, locale="en", source_pdf_sha256=identity["artifact_digests"]["pdf"]["sha256"])
    _verify_certificate(legacy.pdf_bytes, **binding)
    with pytest.raises(_Ineligible):
        _verify_certificate(legacy.pdf_bytes, native_scores=(84, 82), **binding)


def _assert_native_delivery_labels(content, locale):
    from io import BytesIO
    from pypdf import PdfReader

    pages = PdfReader(BytesIO(content), strict=True).pages
    body = "\n".join(page.extract_text() for page in pages[1:])
    if locale == "en":
        assert "CLIENT DELIVERY BLOCKED" not in body
        assert "Client delivery: Blocked" not in body
        assert "NICO | Comprehensive client review | automated draft" not in body
        assert "Requester delivery: Authorized" in body
        assert "Human approval: Pending" in body
        assert "BLOCKED - AUTHORIZED HUMAN" in body
        assert "ASan CTest: 2/2 tests passed." in " ".join(body.split())
    else:
        assert "ENTREGA BLOQUEADA" not in body and "ENTREGA AL CLIENTE BLOQUEADA" not in body
        assert "Entrega al cliente: Bloqueada" not in body
        assert "NICO | revisión integral del cliente | borrador automatizado" not in body
        assert "Entrega al solicitante: Autorizada" in body
        assert "Aprobación humana: Pendiente" in body
        assert "BLOQUEADA - REQUIERE" in body
        assert "ASan CTest: 2/2 pruebas aprobadas." in " ".join(body.split())


@pytest.mark.parametrize(("language", "variant"), [
    ("en", None), ("es-MX", None), ("en", "cpp-only"), ("es-MX", "c-only"), ("en", "mixed"),
])
def test_worker_corroboration_controls_both_editions(language, variant, monkeypatch, tmp_path):
    import sqlite3
    from unittest.mock import Mock
    from scripts.qualify_owned_requester_native import _observe_native_authorization

    worker_confirmed = variant is not None
    app, store, record, recipient, policy = _native_issuer_fixture(language, variant, monkeypatch, tmp_path)

    async def sweep():
        async with native_issuer_client(app) as client:
            return await reconcile_requester_reports(client, policy=policy)

    if worker_confirmed:
        observer = _observe_native_authorization(
            tmp_path, variant, missing=False, authorize=requester.ordinary.require_automated_delivery_authorization,
        )
        monkeypatch.setattr(requester.ordinary, "require_automated_delivery_authorization", observer)
        run = record["identity"]["run_id"]
        for control in ("mismatch-denied", "wrong-run-denied", "missing-row-denied"):
            if control == "wrong-run-denied":
                (tmp_path / "test-wrong-run").touch()
            elif control == "missing-row-denied":
                (tmp_path / "test-missing-evidence").touch()
            with monkeypatch.context() as held:
                renderer = Mock(side_effect=AssertionError("mismatch reached renderer"))
                held.setattr(requester.report_issuance, "_prepare_automated_delivery_pdf", renderer)
                result = asyncio.run(sweep())
                assert result["blocked"] == 1 and result["activated"] == 0
                assert (tmp_path / f"{control}-{run}").is_file()
                renderer.assert_not_called()
            with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
                assert db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
                assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)
            for locale in ("en", "es-MX"):
                with pytest.raises(DownloadUnavailable):
                    private_download(recipient, Edition(run, locale), store=store.for_authorized_run(store.bound_run(run, recipient)))
        (tmp_path / "restore-verified-evidence").touch()

    result = asyncio.run(sweep())
    assert result["activated"] == int(worker_confirmed) and result["blocked"] == int(not worker_confirmed)
    run_id = record["identity"]["run_id"]
    bound = store.bound_run(run_id, recipient)
    if worker_confirmed:
        assert set(store.available_locales(bound)) == {"en", "es-MX"}
        for locale in ("en", "es-MX"):
            edition = Edition(run_id, locale)
            first = private_download(recipient, edition, store=store.for_authorized_run(bound))
            second = private_download(recipient, edition, store=store.for_authorized_run(bound))
            assert first.content.startswith(b"%PDF-") and first.content == second.content
            _assert_native_delivery_labels(first.content, locale)
        return
    assert store.available_locales(bound) == []
    for locale in ("en", "es-MX"):
        with pytest.raises(DownloadUnavailable):
            private_download(recipient, Edition(run_id, locale), store=store.for_authorized_run(bound))


@pytest.mark.parametrize("stages", [None, {"dependency_security_static_analysis": {"scanner_execution_records": 7}},
                                     {"repository_and_delivery_evidence": {"repository_evidence": {"execution_input_manifest": 3}}}])
def test_malformed_stage_data_withholds_without_raising(stages):
    assert not native_evidence_allows_issuance({"identity": {"commit_sha": "a" * 40}, "stage_results": stages}, {})


@pytest.mark.parametrize(("locale", "summary_present"), [("en", True), ("es-MX", True), ("en", False)])
def test_compact_native_findings_survive_render_and_cannot_disappear_from_review(locale, summary_present, monkeypatch):
    identity = dict(run_id="comprun_5251" + "3" * 28, repository="owned/control", commit_sha="a" * 40,
                    customer_id="github-user-12", project_id="github-repository-78", report_language=locale)
    raw = _native_row(identity)
    raw["findings"] = [{"rule_id": "owned"}]
    raw["finding_count"] = 1
    raw["worker_provenance"]["canonical_projection"]["finding_population_sha256"] = _digest(raw["findings"])
    summary = {"by_tool": {"cppcheck": {"raw": raw["finding_count"]}}} if summary_present else {}
    row, = compact_scanner_records(dict(scan_id=raw["scan_id"], scanner_results=[raw], finding_summary=summary),
                                   commit_sha=identity["commit_sha"])
    assert row["finding_count"] == 1 and row["findings"] == []
    # With just the compact row, the synthetic report builder has no detailed
    # scanner candidates. The retained count cannot be reported as zero or
    # accepted as proof that there is no review work.
    native = {"paths": ["source.c"], "scanner": row}
    canonical = requester.eligible_requester_package(identity, "owned", native=native)["json"]
    reported, = canonical["scanner_execution_records"]
    assert reported["findings"] == []
    if summary_present:
        assert reported["finding_count"] == 1 and reported["status"] == "completed_with_findings"
    else:
        assert reported["finding_count"] is None and not reported["completed"]
    assert not canonical["assessment"]["canonical_scanner_finding_register"]["findings"]
    monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, canonical=None: True)
    stages = requester.owned_source_stages(identity["commit_sha"], paths=native["paths"])
    stages["dependency_security_static_analysis"] = {"scanner_execution_records": [row]}
    assert not native_evidence_allows_issuance({"identity": identity, "stage_results": stages}, canonical)


@pytest.mark.parametrize("invalid", [None, False, -1, "0"])
def test_invalid_compact_native_count_is_not_a_verified_zero(invalid):
    from nico.comprehensive_client_readiness_v59 import _scanner_state

    row = dict(scanner_name="cppcheck", compact_record=True, raw_findings_embedded=False, findings=[],
               finding_count=invalid, finding_summary={"raw": 0}, completed=True, verified=True,
               exact_commit_match=True, status="completed_no_findings")
    state = _scanner_state(row)
    assert state["status"] == "partial" and not state["completed"] and not state["verified"]


@pytest.mark.parametrize("summary", [{}, {"raw": False}, {"raw": 1}, {"raw": 0}])
def test_verified_compact_zero_requires_matching_native_summary(summary):
    from nico.comprehensive_client_readiness_v59 import _scanner_state

    row = dict(scanner_name="cppcheck", compact_record=True, raw_findings_embedded=False, findings=[],
               finding_count=0, finding_summary=summary, completed=True, verified=True,
               exact_commit_match=True, status="completed")
    state = _scanner_state(row)
    assert state["verified"] is (type(summary.get("raw")) is int and summary["raw"] == 0)
