"""Authorize a detached requester worker against the same live ordinary session."""
from functools import partial
from os import environ

from nico.assessment_cpp_configure_first_contract import SCHEMA_V4
from nico.assessment_cpp_production_selection import REQUESTER_CTEST_MODE, _settings, configure_first_contract

from .download_binding import Principal
from .run_identity import is_requester_run_id


class NativeSessionUnavailable(PermissionError):
    """A pinned run exists but this serving worker has no live requester locator."""


def current_requester_worker_release(identity, image):
    from nico.github_actions_proof_auth_v1 import expected_release_sha

    if environ.get("NICO_CPP_CONFIGURE_FIRST_ENABLED") != REQUESTER_CTEST_MODE:
        return False
    try:
        serving_release = expected_release_sha()
    except ValueError:
        return False
    qualification = _settings(environ, serving_release)
    return (qualification is not None and identity.release_revision == serving_release
            and qualification["image_config_id"] == image)


def require_requester_claim(identity, contract, connection, checker):
    from nico.assessment_worker_jobs import JobConflict, _digest
    from nico.comprehensive_run_store import _decode_json_object_payload

    fields = (identity.run_id, identity.repository_id, identity.revision, identity.customer_id, identity.project_id)
    if identity.customer_id.startswith("github-user-") or identity.project_id.startswith("github-repository-"):
        qualification = _settings(environ, identity.release_revision)
        configuration = contract.get("configuration", {}) if isinstance(contract, dict) else {}
        if (environ.get("NICO_CPP_CONFIGURE_FIRST_ENABLED") != REQUESTER_CTEST_MODE
                or qualification is None or not isinstance(configuration, dict) or configuration.get("schema") != SCHEMA_V4
                or _digest(contract) != identity.contract_sha256
                or contract != configure_first_contract(SCHEMA_V4, configuration.get("expected_tree_sha"),
                                                        qualification["image_config_id"])):
            raise JobConflict("worker_requester_qualification_required")
        check = getattr(checker, "require", None)
        if callable(check) and check(*fields) is True:
            return
    else:
        # A manual Comprehensive run can share the four-hex prefix. Confirm its
        # exact canonical identity, including any associated intake reservation.
        try:
            row = connection.execute(
                "SELECT i.run_id AS intake_run, i.payload, i.status, i.accepted_commit_sha "
                "FROM nico_comprehensive_runs r LEFT JOIN nico_comprehensive_intake_reservations i ON i.run_id=r.run_id "
                "WHERE r.run_id=%s AND r.repository=%s AND r.commit_sha=%s AND r.customer_id=%s AND r.project_id=%s",
                fields).fetchone()
            if row:
                if row["intake_run"] is None:
                    return
                intake = _decode_json_object_payload(row["payload"])
                if (row["status"] == "accepted" and row["accepted_commit_sha"] == identity.revision
                        and "requester_binding" not in intake and intake.get("run_id") == identity.run_id
                        and intake.get("repository") == identity.repository_id
                        and intake.get("customer_id") == identity.customer_id and intake.get("project_id") == identity.project_id):
                    return
        except Exception:
            pass
    raise JobConflict("worker_requester_authority_required")


class NativeWorkerAuthority:
    def __init__(self, handoff, policy):
        self.handoff = handoff
        self.policy = policy

    def __call__(self, run_id, repository, commit_sha, customer_id, project_id):
        try:
            return self.require(run_id, repository, commit_sha, customer_id, project_id)
        except NativeSessionUnavailable:
            return False

    def require(self, run_id, repository, commit_sha, customer_id, project_id):
        handoff, policy = self.handoff, self.policy
        if (environ.get("NICO_CPP_CONFIGURE_FIRST_ENABLED") != REQUESTER_CTEST_MODE
                or environ.get("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED") != "1"
                or not is_requester_run_id(run_id) or policy is None or policy.commit_sha != commit_sha
                or handoff is None or getattr(handoff, "_pinned_scope", None) != policy
                or getattr(handoff.reports, "_pinned_scope", None) != policy
                or not callable(getattr(handoff.reports, "can_continue", None))
                or not callable(getattr(handoff, "_run_session", None))):
            return False
        try:
            principal = Principal("https://github.com", str(policy.recipient_actor_id))
            run = handoff.reports.store.bound_run(run_id, principal)
            if (run.run_id != run_id or run.repository != repository or run.commit != commit_sha
                    or customer_id != f"github-user-{run.actor_id}" or project_id != f"github-repository-{run.scope.repository_id}"
                    or run.terminal or run.status not in ("ready", "running")
                    or not policy.allows_pinned_request(run.actor_id, run.scope, run.commit)):
                return False
            # Keep only an opaque locator, using the ordinary token lifetime and SQL session binding.
            key = handoff.native_session_key(run_id, run.actor_id)
            if key is None:
                raise NativeSessionUnavailable()
            session = partial(handoff._run_session, key, require_accepted=False)
            return (handoff.reports.can_continue(run_id, current_session=session, expected=run) is True
                    and environ.get("NICO_CPP_CONFIGURE_FIRST_ENABLED") == REQUESTER_CTEST_MODE
                    and environ.get("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED") == "1"
                    and policy.allows_pinned_request(run.actor_id, run.scope, run.commit))
        except NativeSessionUnavailable:
            raise
        except Exception:
            # Neither stale provider standing nor a storage/provider error grants execution.
            return False
