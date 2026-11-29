from pathlib import Path

import yaml


def test_live_proof_uploads_are_success_only_and_select_one_receipt():
    workflow_root = Path(".github/workflows")
    browser_receipt = "${{ runner.temp }}/nico-browser-receipt/browser-receipt.json"
    expected = {
        ("spanish-comprehensive-production-proof.yml", "spanish-comprehensive"): [
            "${{ runner.temp }}/nico-source-receipt/spanish-comprehensive-receipt.json"
        ],
        ("spanish-comprehensive-production-proof.yml", "blocked-run-diagnostic"): [],
        ("mobile-restart-production-proof.yml", "live-production"): [browser_receipt],
        ("ios-webkit-paint-proof.yml", "live-production"): [browser_receipt],
        ("two-service-production-acceptance.yml", "live-production"): [
            "unified-public/unified-acceptance-receipt.json"
        ],
        ("phase1-completion-bound-report.yml", "bind"): [],
    }
    for (workflow, job), paths in expected.items():
        steps = yaml.safe_load((workflow_root / workflow).read_text())["jobs"][job]["steps"]
        _assert_receipt_uploads(steps, paths)

    unified = yaml.safe_load((workflow_root / "two-service-production-acceptance.yml").read_text())
    steps = unified["jobs"]["live-production"]["steps"]
    names = [step["name"] for step in steps]
    failure = names.index("Publish failed production acceptance status")
    assert failure > names.index("Bind and verify the original four-phase report privately")
    assert steps[failure]["if"] == "failure() || cancelled()"

    composite = Path(".github/actions/bind-private-completion/action.yml")
    _assert_receipt_uploads(
        yaml.safe_load(composite.read_text())["runs"]["steps"],
        ["${{ runner.temp }}/nico-four-phase-receipt/private-binding-receipt.json"],
    )


def _assert_receipt_uploads(steps, paths):
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert [step["with"]["path"] for step in uploads] == paths
    for step in uploads:
        assert step.get("if", "success()") == "success()"
        assert step["with"]["if-no-files-found"] == "error"


def test_default_live_production_proofs_are_serialized() -> None:
    mobile = Path(".github/workflows/mobile-restart-production-proof.yml").read_text(encoding="utf-8")
    ios = Path(".github/workflows/ios-webkit-paint-proof.yml").read_text(encoding="utf-8")

    for workflow in (mobile, ios):
        header = workflow.split("\njobs:", 1)[0]
        assert "workflow_run:" in header
        assert "Spanish Comprehensive Production Proof" in header
        assert "push:" not in header
        assert "workflow_dispatch:" not in header
        live = yaml.safe_load(workflow)["jobs"]["live-production"]["steps"]
        download, = [step for step in live if step.get("uses", "").startswith("actions/download-artifact@")]
        assert download["with"]["run-id"] == "${{ github.event.workflow_run.id }}"
        assert download["with"]["path"] == "source-proof"
        assert "${{ github.event.workflow_run.run_attempt }}" in download["with"]["name"]
        assert "--source-receipt source-proof/spanish-comprehensive-receipt.json" in workflow
        assert "github.event.workflow_run.run_attempt" in workflow
        assert "${{ github.run_attempt }}" in workflow
    assert "Wait for exact-SHA Mobile production proof" in ios
    assert 'required_context = "NICO Mobile Restart Production Proof"' in ios

    spanish_wait = mobile.index("Download sole Comprehensive run handoff")
    mobile_launch = mobile.index("Prove recovery and exact-run review PDF download")
    assert spanish_wait < mobile_launch

    mobile_wait = ios.index("Wait for exact-SHA Mobile production proof")
    ios_launch = ios.index("Prove WebKit intake, bilingual failure layout, recovery, and review PDF download")
    assert mobile_wait < ios_launch


def test_serialization_does_not_cancel_immutable_release_proofs() -> None:
    spanish = Path(".github/workflows/spanish-comprehensive-production-proof.yml").read_text(encoding="utf-8")
    mobile = Path(".github/workflows/mobile-restart-production-proof.yml").read_text(encoding="utf-8")
    ios = Path(".github/workflows/ios-webkit-paint-proof.yml").read_text(encoding="utf-8")

    assert "cancel-in-progress: false" in spanish
    assert "cancel-in-progress: false" in mobile
    assert "cancel-in-progress: false" in ios


def test_sole_fresh_producer_fails_closed_on_wrong_production_scope() -> None:
    spanish = Path(
        ".github/workflows/spanish-comprehensive-production-proof.yml"
    ).read_text(encoding="utf-8")

    assert 'test "${NICO_PRODUCTION_FRONTEND_URL}" = "https://app.nicoaudit.com"' in spanish
    assert 'NICO_REQUIRE_PINNED_PRODUCTION_FIXTURE: "1"' in spanish
    assert 'python3 scripts/nico_production_ci_fixture.py --github-env "$GITHUB_ENV"' in spanish
    assert 'test "${GITHUB_REF}" = "refs/heads/main"' in spanish
    assert 'test "$(git rev-parse HEAD)" = "${RELEASE_SHA}"' in spanish
    assert 'test -n "${ACTIONS_ID_TOKEN_REQUEST_URL:-}"' in spanish
    assert 'test -n "${ACTIONS_ID_TOKEN_REQUEST_TOKEN:-}"' in spanish


def test_closure_chain_has_bounded_fixture_producer_and_consumer_only_downstream() -> None:
    paths = {
        name: Path(".github/workflows") / name
        for name in (
            "spanish-comprehensive-production-proof.yml",
            "mobile-restart-production-proof.yml",
            "ios-webkit-paint-proof.yml",
            "two-service-production-acceptance.yml",
        )
    }
    workflows = {
        name: path.read_text(encoding="utf-8") for name, path in paths.items()
    }

    producer = workflows["spanish-comprehensive-production-proof.yml"]
    assert producer.count(
        "python scripts/spanish_comprehensive_authenticated_live_acceptance_v1.py"
    ) == 2
    assert producer.count(
        "python scripts/spanish_comprehensive_authenticated_existing_run_recovery_v1.py"
    ) == 1
    assert "id-token: write" in producer
    assert "NICO_SPANISH_PROOF_ENGAGEMENT_FIXTURE: excluded" in producer
    assert "Run explicit authenticated exclusion-state Comprehensive proof" in producer
    for name, source in workflows.items():
        if name == "spanish-comprehensive-production-proof.yml":
            continue
        assert "python scripts/spanish_comprehensive_live_acceptance" not in source
        assert "python scripts/spanish_comprehensive_authenticated_live_acceptance" not in source
        assert "/comprehensive-intake" not in source
        assert "/continue" not in source
        assert "--source-receipt source-proof/spanish-comprehensive-receipt.json" in source
        assert '--source-workflow-run-attempt "${SOURCE_RUN_ATTEMPT}"' in source
