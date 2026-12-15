"""Private, in-process Architecture study. No paths, caller decisions or trust writes.

The host delivers committed outputs to their intended audience. Only status
codes return to the operator. No prediction is available to blind labelers.
"""
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from hmac import compare_digest
import inspect
import json
import re
from threading import Lock
from typing import Callable

from nico import ordinary_architecture_approval as policy
from nico import ordinary_architecture_custody_v1 as intake
from nico import ordinary_architecture_decision as custody
from nico import ordinary_architecture_review_export as exports
from nico import ordinary_internal_architecture_review_v1 as internal
from nico import ordinary_review_outbox_v1 as outbox
from nico import ordinary_review_sessions_v1 as sessions
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.self_serve_candidate.run_identity import is_canonical_run_id
from scripts import ordinary_architecture_review as review
from scripts import ordinary_reviewer_enrollment_v1 as enrollment
from scripts import ordinary_reviewer_standing_reader_v1 as standing
from scripts.ordinary_architecture_review import _encode, _sha

_VERSION = custody.STUDY
_COHORTS = ("calibration", "holdout")
_LABELERS = tuple(s + suffix for s in _COHORTS for suffix in ("_first", "_second"))
_ROLES = ("author", "adjudicator", "approver", *_LABELERS)
_STEPS = ("freeze", "labels", "adjudicate", "calibration", "seal", "holdout", "measurements", "approval")


@dataclass(frozen=True, slots=True, repr=False)
class StudyPlan:
    """Release-selected native function and independently authorized input pins."""

    commit: str
    tree: str
    rubric_sha256: str
    calibration_cases_sha256: str
    holdout_cases_sha256: str
    excluded_cases_sha256: str
    split_evidence_sha256: str
    participants: tuple[tuple[str, str], ...]
    evaluate: Callable


_PLAN: StudyPlan | None = None
_LOCK = Lock()


class _Blocked(Exception):
    pass


def _require(ok, reason):
    if not ok:
        raise _Blocked(reason)


def _canonical(raw):
    value = json.loads(raw, object_pairs_hook=review._unique)
    _require(raw == _encode(value), "study_encoding_invalid")
    return value


def _reject_predictions(reference):
    """A signed wrapper cannot turn internal output into a human reference."""
    internal_versions = (review.boundary.VERSION, review.candidate.VERSION, review.diagnostic.RULE, internal.VERSION)
    excluded_rules = (review.boundary.RULE, review.boundary.BOOTSTRAP_RULE, review.diagnostic.RULE)
    pending = [reference]
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            # Also catch a single extracted NICO worksheet finding, whose
            # nested descriptor retains the excluded development rule.
            version = value.get("version")
            _require(value.get("independent") is not False and value.get("split") != "excluded"
                     and value.get("rule") not in excluded_rules
                     and version not in internal_versions and "raw_prediction" not in value
                     and not (isinstance(version, str) and version.startswith("nico.ordinary-architecture-conformance.")),
                     "independent_reference_required")
            pending.extend(value.values())


def _case_origin(case, origin):
    """Rejoin custody's independent export metadata, including the run, before labeling."""
    evidence = case["evidence"]
    if evidence is None:
        _require(origin.get("status") in ("missing", "failed", "not_applicable")
                 and type(origin.get("reason")) is str and origin["reason"].strip()
                 and not any(origin.get(k) is not None for k in
                             ("receipt_sha256", "observation_sha256", "export_sha256")),
                 "absent_projection_not_accounted")
        return
    _require(origin["status"] == "verified" and is_canonical_run_id(origin["run_id"]),
             "study_origin_unverified")
    binding = RunBinding(origin["repository"], origin["run_id"], origin["commit_sha"], origin["tree_sha"],
                         origin["evidence_ledger_id"], origin["customer_id"], origin["project_id"])
    export = exports._protected_export(binding, evidence, evidence["receipt"])
    _require((export.snapshot_id, export.receipt_sha256, export.observation_sha256, export.sha256) ==
             (origin["snapshot_id"], origin["receipt_sha256"], origin["observation_sha256"],
              origin["export_sha256"]), "study_export_mismatch")


def _revision(plan):
    from nico import ordinary_reviewer_callback_v1 as callback
    from scripts import ordinary_reviewer_ingress_v1 as ingress
    from scripts import ordinary_reviewer_operator_v1 as operator
    from scripts import ordinary_reviewer_sessions_v1 as host
    from scripts import ordinary_reviewer_identity_v1 as identity
    from scripts import ordinary_reviewer_publisher_v1 as publisher

    source = review._study_source(plan.commit, plan.tree)
    review._pins(plan.tree, source=source, extra_sources=(
        __file__, custody.__file__, intake.__file__, exports.__file__, enrollment.__file__, internal.__file__,
        callback.__file__, ingress.__file__, operator.__file__, host.__file__, identity.__file__,
        publisher.__file__, enrollment.binding.__file__, standing.__file__, outbox.__file__,
        sessions.__file__, inspect.getfile(plan.evaluate)))
    pins = policy.candidate_pins(plan.evaluate)
    try:
        policy.study_scoring_contract(plan.evaluate)
    except ValueError as exc:
        # Fail before a plan can be signed or participants admitted. The
        # authenticated rubric must still match this declaration at freeze.
        raise review.SourceError(str(exc)) from exc
    inputs = [plan.rubric_sha256, plan.calibration_cases_sha256, plan.holdout_cases_sha256,
              plan.excluded_cases_sha256, plan.split_evidence_sha256]
    _require(all(map(policy._digest, inputs)), "study_input_pins_missing")
    custodians = enrollment._trust()
    return _sha(_encode([_VERSION, plan.commit, plan.tree, pins, inputs, plan.participants,
                         custodians.owner, custodians.reviewer, custodians.session_issuer]))


def _participants(plan, pins):
    roster = dict(plan.participants)
    _require(len(plan.participants) == len(_ROLES) and set(roster) == set(_ROLES),
             "study_roster_incomplete")
    roster.update(custodian=pins.owner, reviewer=pins.reviewer)
    people = tuple(roster.values())
    _require(all(map(enrollment.binding._identifier, people))
             and all(re.fullmatch(r"github:[1-9][0-9]*", name) for name in people)
             and len(set(map(policy._principal, people))) == len(people), "study_role_conflict")
    return roster


def _scope(root, previous, phase):
    _require(phase in _STEPS, "study_phase_unknown")
    return custody.study_scope(root, previous, phase)


class _Study:
    """One custodian process. Only the authority can advance the durable head."""

    def __init__(self):
        self.plan = _PLAN
        self.source = custody._AUTHORITY
        self.root = self.head = _revision(self.plan)
        self.step = 0
        self.since = datetime.min.replace(tzinfo=UTC)
        self.pins = enrollment._trust()
        self.people = _participants(self.plan, self.pins)
        self.prediction_started = False
        self.pair = None
        self.claimed = False
        self.failed = False
        self.pending_failure = None

    def __reduce_ex__(self, protocol):
        raise TypeError("private_study_not_serializable")

    def _read(self, role, name, *, expected=None):
        self.guard()
        # Only internal phase, role and document names. Do not reveal a
        # private criterion name or its evidence commitment.
        document = "check_evidence" if name.startswith("check_") else name
        status = f"study_{_STEPS[self.step]}_{role}_{document}"
        try:
            record = self.source.read(head=self.head, role=role, name=name, standing=self.pair,
                                      scope_sha256=self.scope, purpose=self.purpose)
        except intake._InvalidInput:
            raise _Blocked(status + "_invalid") from None
        self.guard()
        _require(record is not None, status + "_missing")
        _require(type(record) is custody.Attestation and record.role == role and record.name == name
                 and record.head == self.head
                 and type(record.recorded_at) is datetime and record.recorded_at.tzinfo is UTC
                 and self.since < record.recorded_at <= datetime.now(UTC)
                 and type(record.body) is bytes and record.body and policy._digest(record.digest)
                 and record.digest == _sha(record.body)
                 and (expected is None or record.digest == expected), status + "_invalid")
        _require(record.principal == self.people[role], "study_identity_changed")
        if role in _ROLES:
            _require(record.independent_of_producers is True, "independent_participant_required")
        self.inputs[name] = [role, record.principal, record.digest, record.recorded_at.isoformat(),
                             record.independent_of_producers]
        return record

    def _commit(self, audience, output, *, claim=False, release=None):
        _require(_revision(self.plan) == self.root, "study_producer_changed")
        _require(self.source.complete_batch(), "study_unexpected_documents")
        outputs = output if audience is None else {audience: output}
        deliveries = tuple(custody.Delivery(role, self.people[role], _encode(data))
                           for role, data in outputs.items())
        if release is not None:
            _require(policy.valid_candidate(release), "architecture_approval_rejected")
            approval = policy._document(release.approval)
            start = policy._instant(approval["valid_from"])
            end = policy._instant(approval["valid_until"])

        def check_current(transaction):
            roles = self.source.current_participants(transaction.cursor, root=self.root, scope_sha256=self.scope)
            _require(type(roles) is dict and roles == self.people, "study_role_withdrawn")
            self.guard()
            if release is not None:
                _require(start <= datetime.now(UTC) < end, "architecture_approval_inactive")

        # Both the durable head and the recipient-specific outbox are staged
        # under the host's authoritative logout/role transaction. A lost grant
        # while waiting for a write must roll back the entire transition.
        with enrollment._decision_boundary(self.pins) as transaction:
            check_current(transaction)
            now = datetime.now(UTC)
            event = _encode({"version": _VERSION, "previous": self.head, "phase": _STEPS[self.step],
                             "claim": claim, "inputs": self.inputs,
                             "outputs": [[d.role, d.principal, _sha(d.body)] for d in deliveries],
                             "recorded_at": now.isoformat()})
            grant = transaction.authorized(self.purpose, self.scope)
            deadline = min(grant.expiry, end.astimezone(UTC)) if release is not None else grant.expiry
            transaction.limit(deadline)
            staged = outbox.stage(transaction.cursor, root=self.root, previous=self.head,
                                  event=event, deliveries=deliveries, grant_id=grant.grant_id,
                                  expires_at=min(transaction.deadline, deadline))
            _require(type(staged) is str and staged == _sha(event), "study_commit_denied")
            check_current(transaction)
        self.head, self.since = staged, now
        if release is not None:
            self.approval_event = grant.grant_id, now
        self.inputs = {}
        self.claimed = claim

    def _cases(self, split):
        pin = getattr(self.plan, split + "_cases_sha256")
        record = self._read("custodian", split + "_cases", expected=pin)
        rows = review._case_rows(_canonical(record.body))
        if split != "excluded":
            for case in rows:
                if case["evidence"] is not None:
                    review.candidate._verified_input(case["evidence"])
        return rows

    def _opportunities(self, split):
        return partial(review._opportunities, tree=self.plan.tree,
                       rubric_sha256=self.plan.rubric_sha256, split=split, units=self.units)

    def _freeze(self):
        plan = self.plan
        author = self._read("author", "rubric", expected=plan.rubric_sha256)
        self.rubric = author.body
        rubric = policy._document(self.rubric)
        common = policy.freeze_rubric(self.rubric, evaluate=plan.evaluate)
        _require(rubric["author"] == author.principal, "rubric_author_mismatch")
        # One snapshot row per declared criterion plus a row per path for
        # module criteria. The reviewed evaluator owns these exact units.
        self.units = rubric["criteria"]["static_measurement"].get("blind_criteria")
        _require(type(self.units) is dict and self.units
                 and all(k.strip() and v in ("snapshot", "module") for k, v in self.units.items()),
                 "blind_criteria_unsupported")
        audit = self._read("custodian", "split_evidence", expected=plan.split_evidence_sha256)
        cases = {s: self._cases(s) for s in review._SPLITS}
        # Even a projection that could not be captured needs an independently
        # authenticated origin. Cover exactly this population.
        origins = policy._document(audit.body)["origins"]
        _require(origins.keys() == {c["case_id"] for rows in cases.values() for c in rows},
                 "split_audit_population_mismatch")
        for split, rows in cases.items():
            for case in rows:
                origin = origins[case["case_id"]]
                _require(origin["split"] == split and origin["case_sha256"] == _sha(_encode(case)),
                         "split_audit_case_mismatch")
                _case_origin(case, origin)
        self.absent = {key: row["status"] for key, row in origins.items()
                       if row["split"] != "excluded" and row["status"] != "verified"}
        review._validate_split(cases, rubric, origins=origins)
        self.families = {s: len({review.split_policy.family_key(c["family_id"]) for c in cases[s]})
                         for s in _COHORTS}
        self.manifests = {s: review._manifest(rows, self._opportunities(s)) for s, rows in cases.items()}
        self.frozen = {"version": review._FREEZE, "tree": plan.tree,
                       "pins": policy.candidate_pins(plan.evaluate), "rubric_sha256": common["rubric_sha256"],
                       "manifests": {s: _sha(_encode(m)) for s, m in self.manifests.items()}}
        self.worksheets = {s: [item for case in cases[s] for item in self._opportunities(s)(case)]
                           for s in _COHORTS}
        # Custody's case identifier may contain hints about the disposition
        # or population. Return opaque locators for blind work only.
        self.blanks = {s: [{**row, "case_id": _sha(_encode([self.root, row["case_id"]]))}
                           for row in self.worksheets[s]] for s in _COHORTS}
        self._commit(None, {role: {"worksheet": self.blanks[role.split("_")[0]]}
                            for role in _LABELERS})

    def _labels(self):
        used = set()
        self.labels = {}
        for split in _COHORTS:
            self.labels[split] = {}
            for position in ("first", "second"):
                role = split + "_" + position
                att = self._read(role, role + "_labels")
                rows = _canonical(att.body)
                pins = review._validate_worksheet(self.blanks[split], rows)
                _require(used.isdisjoint(pins), "blind_label_reused")
                used.update(pins)
                self.labels[split][position] = {r["opportunity_id"]: r["decision_sha256"] for r in rows}
        self._commit("adjudicator", {"labels": self.labels, "inventory": self.frozen,
                                     "manifests": {s: self.manifests[s] for s in _COHORTS}})

    def _adjudicate(self):
        decisions = {}
        template = review._form(self.plan.tree, "proposal/decision-record.template",
                                source=review._study_source(self.plan.commit, self.plan.tree))
        for split in _COHORTS:
            att = self._read("adjudicator", split + "_decisions")
            records = _canonical(att.body)
            cases = {row["case_id"]: row["case_sha256"] for row in self.manifests[split]}
            labels = self.labels[split]
            worksheet = []
            for row in records:
                key = row["opportunity_id"]
                refs = row["source_evidence_refs"]
                rationale = row["adjudication_rationale"]
                reference = row["reference"]
                _require(row.keys() == template.keys() and type(refs) is list and refs
                         and all(type(ref) is str and ref.strip() for ref in refs)
                         and type(rationale) is str and rationale.strip()
                         and type(reference) is dict and reference.get("disposition") in
                         ("observed", "unknown", "outside_scope")
                         and (reference.get("findings") is not None if reference["disposition"] == "observed"
                              else type(reference.get("reason")) is str and reference["reason"].strip()),
                         "adjudication_incomplete")
                _reject_predictions(reference)
                _require(row["inventory_sha256"] == _sha(_encode(self.frozen))
                         and row["case_sha256"] == cases[row["case_id"]]
                         and row["adjudicator_ref"] == att.principal
                         and row["first_label_sha256"] == labels["first"][key]
                         and row["second_label_sha256"] == labels["second"][key]
                         and self.since < policy._instant(row["adjudicated_at"]) <= att.recorded_at
                         and type(row["initial_disagreement"]) is bool,
                         "adjudication_unbound")
                item = {k: row[k] for k in ("opportunity_id", "case_id", "criterion", "path")}
                worksheet.append({**item, "decision_sha256": _sha(_encode(row))})
            review._validate_worksheet(self.worksheets[split], worksheet)
            decisions[split] = _sha(_encode(worksheet))
        self.adjudication = _sha(_encode(decisions))
        self._commit("adjudicator", {"adjudication_sha256": self.adjudication, "decisions": decisions})
        del self.worksheets, self.blanks, self.labels

    def _predict(self, split):
        _require(not self.prediction_started, "prediction_already_claimed")
        rows = self._cases(split)
        _require(self.source.complete_batch(), "study_unexpected_documents")
        _require(review._manifest(rows, self._opportunities(split)) == self.manifests[split],
                 "cohort_changed")
        if not self.claimed:
            # The resulting head was unknowable before commit. Stop for both
            # signatures on that exact new scope. A restart cannot replay it.
            self._commit("custodian", {"consume": split}, claim=True)
            return False
        self.prediction_started = True
        predictions = []
        for case in rows:
            with enrollment._decision_boundary(self.pins) as tx:
                self.guard()
                roles = self.source.current_participants(tx.cursor, root=self.root, scope_sha256=self.scope)
                _require(roles == self.people, "study_role_withdrawn")
            evidence = case["evidence"]
            missing = sorted(set(case["module_paths"]) - (evidence["source_modules"].keys() if evidence else set()))
            # Keep unsupported opportunities in their original cohort as
            # abstentions. No prediction may substitute for a missing origin.
            reason = ("projection_" + self.absent[case["case_id"]] if evidence is None
                      else "inventory_gap" if missing else custody.origin_status(evidence))
            result = self.plan.evaluate(evidence) if reason == "verified" else None
            _require(result is None or type(result) is int and 0 <= result <= 100, "prediction_invalid")
            if reason == "verified":
                reason = "evaluator_abstained" if result is None else None
            predictions.append({"case_id": case["case_id"], "raw_prediction": result,
                                "review_abstention": reason, "unobserved_modules": missing})
        self._commit("adjudicator", {"split": split, "predictions": predictions})
        self.prediction_started = False
        return True

    def _seal(self):
        att = self._read("adjudicator", "calibration")
        review._calibration_record(att.body, self.frozen, policy._document(self.rubric),
                                   source=review._study_source(self.plan.commit, self.plan.tree))
        record = policy._document(att.body)
        _require(record["adjudicator"] == att.principal and record["adjudication_sha256"] == self.adjudication
                 and record["split_evidence_sha256"] == self.plan.split_evidence_sha256
                 and self.since < policy._instant(record["frozen_at"]) <= att.recorded_at,
                 "calibration_freeze_mismatch")
        self.calibration = att.body
        self._commit("custodian", {"independent_calibration_sha256": att.digest})

    def _measurements(self):
        result = self._read("adjudicator", "holdout_result")
        support = self._read("adjudicator", "support")
        fields = policy._document(result.body)
        counts = policy._document(support.body)
        _require(fields["adjudicator"] == result.principal
                 and self.since < policy._instant(fields["evaluated_at"]) <= result.recorded_at
                 and fields["independent_calibration_sha256"] == _sha(self.calibration)
                 and counts["holdout_result_sha256"] == result.digest
                 and all(counts["cohorts"][s]["families"] == self.families[s] for s in _COHORTS),
                 "holdout_measurement_mismatch")
        rubric = policy._document(self.rubric)
        common = policy.freeze_rubric(self.rubric, evaluate=self.plan.evaluate)
        support_met = policy._support_record(
            counts, rubric["criteria"]["review_protocol"], rubric=self.plan.rubric_sha256,
            calibration=_sha(self.calibration), holdout=result.digest, reviewers=tuple(self.people[r] for r in _LABELERS))
        _require(support_met is not None, "holdout_support_unverified")
        checks_met = policy._holdout_outcome(fields, policy._document(self.calibration),
                                             rubric["holdout_criteria"], common, version=policy.HOLDOUT)
        _require(checks_met is not None, "holdout_measurement_mismatch")
        for name, check in fields["checks"].items():
            # Never echo private metric names or evidence in a denial.
            self._read("adjudicator", "check_" + _sha(_encode(name)),
                       expected=check["evidence_sha256"])
        # Only complete, authenticated measurements can close the study.
        # If a commit fails, allow only the same bytes to be reattested.
        _require(self.source.complete_batch(), "study_unexpected_documents")
        bundle = _sha(_encode({name: row[2] for name, row in self.inputs.items()}))
        _require(self.pending_failure in (None, bundle), "study_failed_measurements_changed")
        if not checks_met or not support_met:
            self.pending_failure = bundle
            self._commit(None, {})
            self.failed = True
            raise _Blocked("study_holdout_failed_recorded")
        self.result, self.support = result.body, support.body
        self._commit("approver", {"holdout_result_sha256": result.digest, "support_sha256": support.digest})

    def _approval(self):
        decision = self._read("approver", "approval")
        auth = policy.IntakeAuthentication(
            author=self.people["author"], adjudicator=self.people["adjudicator"],
            approved_by=decision.principal, reviewers=tuple(self.people[r] for r in _LABELERS),
            rubric_sha256=_sha(self.rubric), calibration_sha256=_sha(self.calibration),
            holdout_result_sha256=_sha(self.result), evidence_sha256=_sha(self.support), evidence=self.support,
            study_sha256=self.head, approval_sha256=decision.digest)
        release = policy.PolicyRelease(decision.digest, decision.body, self.rubric, self.calibration,
                                       self.result, self.plan.evaluate, auth)
        self._commit("custodian", {"acceptance": custody.acceptance(release), "study_sha256": self.head},
                     release=release)

    def advance(self, token, credential):
        _require(not self.failed, "study_holdout_failed_recorded")
        _require(self.step < len(_STEPS), "study_already_accepted")
        phase = _STEPS[self.step]
        self.purpose, self.scope = _scope(self.root, self.head, phase)
        self.inputs = {}

        def guard():
            _require(self.source is custody._AUTHORITY and self.plan is _PLAN, "study_authority_changed")
            permission = enrollment._permission(token, credential)
            current = enrollment._live_pair(token, credential, scope_sha256=self.scope, purpose=self.purpose)
            _require(self.pins is enrollment._trust() and self.source is custody._AUTHORITY
                     and self.plan is _PLAN and permission == enrollment._permission(token, credential),
                     "study_authority_changed")
            if self.pair is None:
                self.permission = permission
                self.pair = current
            _require(current == self.pair and compare_digest(permission[1], self.permission[1])
                     and permission[2] == self.permission[2], "study_session_changed")

        self.guard = guard
        try:
            guard()
            _require(_revision(self.plan) == self.root, "study_revision_changed")
            if phase in _COHORTS:
                if not self._predict(phase):
                    return phase + "_claimed_new_grant_required"
            else:
                getattr(self, "_" + phase)()
            self.step += 1
            return phase + "_committed"
        finally:
            del self.guard  # Never retain credentials between phases.


_active: _Study | None = None


def last_receipt():
    """Opaque committed event locator for routing. It conveys no read rights."""
    with _LOCK:
        _require(_active is not None and _active.head != _active.root, "study_no_receipt")
        return _active.head


def next_scope():
    """Private signing coordinates only. No cases, labels or predictions."""
    with _LOCK:
        if _active is None:
            root = _revision(_PLAN)
            return _scope(root, root, _STEPS[0])
        _require(not _active.failed, "study_holdout_failed_recorded")
        _require(_active.step < len(_STEPS), "study_already_accepted")
        return _scope(_active.root, _active.head, _STEPS[_active.step])


def input_coordinates():
    """Private non-bearer fields for intake.document_message, before each grant."""
    with _LOCK:
        source = custody._AUTHORITY
        _require(type(source) is intake._Authority and source.host is not None, "study_authority_unconfigured")
        source.study_context()
        _require(_active is None or not _active.failed, "study_holdout_failed_recorded")
        root = _revision(_PLAN)
        head, step = (root, 0) if _active is None else (_active.head, _active.step)
        _require(source.root == root and step < len(_STEPS), "study_scope_unavailable")
        purpose, scope = _scope(root, head, _STEPS[step])
        return dict(root=root, roster_sha256=source.pin, head=head, purpose=purpose, scope=scope)


def approval_coordinates():
    """Return only the final committed locator, grant ID and event time."""
    with _LOCK:
        _require(_active is not None and _active.step == len(_STEPS), "study_not_accepted")
        grant_id, committed_at = _active.approval_event
        return dict(receipt=_active.head, grant_id=grant_id, committed_at=committed_at)


def advance_study(*, token, credential, documents: tuple[intake.SignedInput, ...] = ()) -> str:
    """Run just the next authorized step. Return only a private, bounded reason."""
    global _active
    if _PLAN is None:
        return "study_plan_unconfigured"
    if type(custody._AUTHORITY) is not intake._Authority or custody._AUTHORITY.host is None:
        return "study_authority_unconfigured"
    if not _LOCK.acquire(blocking=False):
        return "study_busy"
    try:
        if _active is None:
            _active = _Study()
        with _active.source.batch(documents):
            return _active.advance(token, credential)
    except review.SourceError as exc:
        return exc.reason
    except _Blocked as exc:
        return str(exc)
    except PermissionError:
        return "study_live_standing_unavailable"
    except Exception:
        if _active is None:
            return "study_revision_unverified"
        return _STEPS[_active.step] + "_input_unverified"
    finally:
        _LOCK.release()
