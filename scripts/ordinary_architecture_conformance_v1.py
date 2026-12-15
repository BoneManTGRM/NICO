"""Private NICO-only Architecture Conformance candidate. Never report scoring."""
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from time import monotonic

from nico import ordinary_architecture_boundary_v1 as boundary
from nico import ordinary_architecture_receipt as projection
from nico import ordinary_direct_imports_v1 as imports
from nico import ordinary_continuity_review_v1 as review
from nico import ordinary_review_sessions_v1 as sessions
from nico.comprehensive_review_decision_v1 import review_artifact_identity
from nico.ordinary_architecture_review_export import _protected_export, _require
from nico.ordinary_requester_capture_lease_v1 import STAGE, _exact_snapshot
from nico.repository_snapshot import repository_snapshot_id
from scripts import ordinary_architecture_review as blind
from scripts import ordinary_continuity_review_v1 as custody
from scripts import ordinary_continuity_source_v1 as continuity
from scripts import ordinary_conformance_display_v1 as display
from scripts import ordinary_reviewer_binding_v1 as reviewer_binding
from scripts import ordinary_reviewer_enrollment_v1 as enrollment
from scripts import ordinary_conformance_screen_v1 as screen

VERSION = "nico.ordinary-architecture-conformance.preview.v1"
_RULES = (boundary.RULE, boundary.BOOTSTRAP_RULE)
_DISPOSITIONS = {"pass": "pass", "violation": "fail",
                 "unresolved": "unknown", "out_of_scope": "not_applicable"}


def _rows(rule, case, snapshot_reader, worksheet, input_sha256):
    expected = tuple(boundary.opportunities(rule))
    trace = boundary.review(case, snapshot_reader, rule=rule)
    rows = trace["opportunities"]
    _require(trace["version"] == boundary.VERSION and trace["rule"] == rule
             and trace["case_id"] == case["case_id"] and trace["input_sha256"] == input_sha256
             and trace["score_effect"] == "none")
    evidence = case["evidence"]
    receipt = evidence["receipt"]
    _require(trace["receipt_sha256"] == receipt["digest"]
             and trace["observation_sha256"] == receipt["facts"]["observation_sha256"]
             and trace["inventory_sha256"] == receipt["facts"]["imports"]["inventory_sha256"])
    unresolved = {}
    for site in evidence["import_classifications"]:
        if site["classification"] == "unresolved":
            unresolved.setdefault(site["source"], set()).add(site["line"])
    result = []
    # Preserve the stable cross-case display ID as well as the exact
    # opportunity committed before reveal. Never join on a line alone.
    blanks = (item for item in worksheet if item.get("rule") == rule)
    for descriptor, row, blank in zip(expected, rows, blanks, strict=True):
        _require(blank["criterion"] == trace["version"] and blank["case_id"] == trace["case_id"]
                 and blank["decision_sha256"] is None
                 and all(row[k] == blank[k] == v for k, v in descriptor.items())
                 and row["reason"] not in display._UNAVAILABLE and "member_sha256" in trace)
        source = descriptor["source"]
        result.append({
            "id": blind._sha(blind._encode([VERSION, descriptor])),
            "opportunity_id": blank["opportunity_id"],
            "scope": "static_source", "rule": descriptor,
            "status": _DISPOSITIONS[row["status"]], "reason": row["reason"],
            "lines": row["lines"] or [], "member_sha256": trace["member_sha256"],
            "dynamic_lines": receipt["facts"]["imports"]["dynamic"].get(source, []),
            "unresolved_lines": sorted(unresolved.get(source, ())),
            "uncertain_lines": row.get("uncertain_lines", []),
            "literal_present": row["literal_present"],
            "literal_lines": row.get("literal_lines", []),
            "syntax_lines": row.get("syntax_lines", []),
            "direct_call_lines": row.get("direct_call_lines", []),
            "import_lines": row.get("import_lines", []),
            "corroborated_call_lines": row.get("corroborated_call_lines", []),
        })
    return result


def _check_start(runtime, access):
    _require(runtime["reservation"]["status"] == runtime["creation"]["status"] == "verified"
             and all(runtime[key]["status"] in ("verified", "not_applicable")
                     for key in ("before_start_recovery", "after_start_reconciliation"))
             and (access.entry_sha256 is None or runtime["entry"]["status"] == "verified"))


def _freeze(access, record, reservation, direct_policy):
    # Check retained identity and release pins only. Never reveal predictions.
    _check_start(review._start(access, record, reservation), access)
    b = access.run
    for key in ("immutable_repository_snapshot", STAGE):
        stage = record["stage_results"][key]
        _require(key in record["completed_stages"] and stage["stage_id"] == key
                 and stage["status"] == "complete" and all(stage[k] == getattr(b, k)
                     for k in ("run_id", "repository", "commit_sha", "evidence_ledger_id")))
    snapshot = record["stage_results"]["immutable_repository_snapshot"]["snapshot"]
    _require(_exact_snapshot(snapshot, b, repository_snapshot_id(b.run_id, b.repository)))
    # Do not solicit blind commitments against an unavailable or partial
    # receipt. Validate the existing commitment without projecting any sites.
    receipt = record["stage_results"][STAGE]["repository_evidence"]["architecture_receipt"]
    identity = {key: snapshot[key] for key in
                ("run_id", "repository", "customer_id", "project_id", "snapshot_id", "commit_sha", "tree_sha")}
    _require(projection.valid_receipt(receipt, identity) and receipt["version"] == projection.VERSION
             and receipt["status"] == "verified" and receipt["observed"] == receipt["eligible"] > 0
             and not receipt["missing"] and not receipt["facts"]["gaps"])
    return custody._project(access, record, reservation, decisions=None, repo=None, rules=_RULES,
                            direct_policy=direct_policy)


def _declared_rows(scope, worksheet, case, evidence, repo, inventory):
    """Only the authenticated blank population defines a search, including negatives."""
    policy = scope["direct_policy"]
    blanks = [row for row in worksheet if "direct_rule" in row]
    rules = [row["direct_rule"] for row in blanks]
    _require(policy["population_sha256"] == projection._digest(rules))
    if not rules:
        return []
    _require(policy["status"] == "authenticated")
    modules = evidence["source_modules"]
    sources = {rule["source"] for rule in rules} & modules.keys()
    # Drain the verified Git batch, retaining only bounded source bytes.
    # An oversized source cannot turn into a zero-import observation.
    bodies = {path: raw for path, raw in blind.origins.read_members(repo, inventory, sources)
              if len(raw) <= imports.MAX_SOURCE_BYTES}
    observations = imports.observe(rules, evidence, inventory, bodies)
    rows = []
    for blank, observation in zip(blanks, observations, strict=True):
        rule = blank["direct_rule"]
        _require(blank["criterion"] == policy["version"] and blank["case_id"] == case["case_id"]
                 and blank["case_sha256"] == projection._digest(case) and blank["decision_sha256"] is None)
        rows.append({
            "rule": rule, "opportunity_id": blank["opportunity_id"], "observation": observation,
            "source_sha256": modules.get(rule["source"], {}).get("sha256"),
            "target_sha256": modules.get(rule["target"], {}).get("sha256"),
        })
    return rows


def _project(access, record, reservation, *, repo, decisions, direct_policy, export=False):
    _require(isinstance(decisions, Path))
    # Do not reveal observations for an enrolled blind case until the
    # original inventory and decision digests have been rejoined.
    scope, case_binding, _, worksheet, _, study_inventory = custody._study(
        access, reservation, decisions, repo, rules=_RULES, record=record, direct_policy=direct_policy,
    )
    frozen = scope["boundary"]
    pins = dict(scope["pins"])
    if not export:
        _require(display._reviewed_sources(pins))

    runtime, receipt = review.observe(access, record, reservation)
    _check_start(runtime, access)
    _require(receipt is not None and runtime["architecture_input"]["status"] == "verified"
             and runtime["snapshot"]["status"] == "verified")
    stages = record["stage_results"]
    evidence = projection.evaluation_input(
        receipt, stages[STAGE]["repository_evidence"],
        {**record["identity"], "prior_stage_results": stages},
    )
    _require(scope["split"] == "excluded" and receipt["digest"] == case_binding["receipt_sha256"]
             and receipt["version"] == frozen["receipt_version"]
             and evidence is not None and evidence["version"] == frozen["input_version"]
             and receipt["eligible"] == receipt["observed"] > 0
             and not receipt["missing"] and not receipt["facts"]["gaps"])
    inventory_sha256 = receipt["facts"]["imports"]["inventory_sha256"]
    inventory = blind.origins.read_inventory(repo, access.run.commit_sha, access.run.snapshot_tree_sha)
    blind.origins._protected_targets(evidence, *blind.origins._reproduce(repo, inventory, receipt))
    _require(all(row["status"] == "verified" for row in custody.report.observe_report(record).values()))
    if export:
        return _protected_export(access.run, evidence, receipt)
    case = {"case_id": case_binding["case_id"], "evidence": evidence,
            "module_paths": sorted(evidence["source_modules"])}
    input_sha256 = projection._digest(evidence)
    declaration = dict(scope["direct_policy"])
    if declaration["status"] == "authenticated":
        declaration["sites_sha256"] = receipt["facts"]["imports"]["sites_sha256"]
    declared = _declared_rows(scope, worksheet, case_binding, evidence, repo, inventory)

    groups = []
    for rule in _RULES:
        rows = _rows(rule, case, partial(blind._boundary_snapshot, repo), worksheet, input_sha256)
        counts = {key: sum(row["status"] == key for row in rows) for key in _DISPOSITIONS.values()}
        groups.append({"rule": rule, "observations": rows, "counts": counts})
    # A matching document or implementation blob corroborates the selected
    # profile; it never earns conformance credit or proves pipeline behavior.
    observed = continuity.observe_source(repo, access.run, inventory_sha256)
    prerequisites = []
    for name in continuity.PREDICATES:
        row = observed[name]
        _require(row["status"] == "verified")
        prerequisites.append({
            "predicate": name, "scope": "reviewed_bytes_only",
            "locations": continuity.LOCATIONS[name], "policy_sha256": continuity.POLICY_SHA256,
            "status": row["status"], "reason": row["reason"], "member_sha256": row["sha256"],
        })

    rules = [row for group in groups for row in group["observations"]]
    _require(rules and len({row["id"] for row in rules}) == len(rules)
             and [row["opportunity_id"] for row in rules] ==
                 [item["opportunity_id"] for item in worksheet if "rule" in item]
             and frozen["population_sha256"] == blind._sha(blind._encode([row["rule"] for row in rules])))
    b = access.run
    evidence_view = {
        "version": VERSION, "scope": "nico_only_bounded_source_conformance",
        "score_effect": "none", "delivery_capacity_effect": "none",
        "deployment_tree": access.integrated_tree, "source_pins": pins,
        "source": {"run_id": b.run_id, "repository": b.repository, "commit_sha": b.commit_sha,
                   "tree_sha": b.snapshot_tree_sha, "evidence_ledger_id": b.evidence_ledger_id,
                   "revision": access.revision, "integrity_sha256": access.integrity,
                   "enrollment_sha256": case_binding["enrollment_sha256"],
                   "request_sha256": case_binding["request_sha256"],
                   "reservation_sha256": case_binding["reservation_sha256"],
                   "study_inventory_sha256": study_inventory,
                   "decisions_sha256": access.decisions_sha256,
                   "receipt_sha256": receipt["digest"],
                   "observation_sha256": receipt["facts"]["observation_sha256"],
                   "unsupported": receipt["unsupported"],
                   "inventory_sha256": inventory_sha256},
        "population_sha256": frozen["population_sha256"],
        "direct_policy": declaration, "declared_rows": declared,
        "run_binding_sha256": projection._digest(case_binding),
        "input_sha256": input_sha256,
        "evaluator_sha256": frozen["evaluator_sha256"],
        "compatibility_source_prerequisites": prerequisites,
        "control_value": None,
        "unverified_scope": ["canonical_pipeline_continuity", "runtime_isolation"],
        "groups": groups,
    }
    # Derive both views within the same protected read. Do not return the
    # underlying retained run or identities to the display-only caller.
    return display._private_display_pair(evidence_view)


def _authorized_read(challenge, token, credential, repo, *, freeze, decisions=None, export=False,
                     operation=None, recipient=None):
    reason = "private_review_purpose_denied"
    try:
        _require(type(challenge) is enrollment._Challenge and isinstance(repo, Path))
        expected = enrollment._FREEZE if freeze else enrollment._ORIGIN if export else reviewer_binding.PURPOSE
        _require(challenge.purpose == expected)
        preview = not freeze and not export
        browser = challenge.app.state.ordinary_review_browser
        if preview:
            browser.check_conformance(operation, recipient)
        reason = "private_review_standing_denied"
        live, current_stamp = challenge._bind(token=token, credential=credential, freeze=freeze)

        def resolve():
            # No browser lock across provider I/O. Cancellation closes the
            # challenge, and finalizing() orders cancellation with commit.
            if preview:
                _require(monotonic() < operation.deadline)
            current = live()
            if preview:
                _require(current_stamp() == operation.predecessor and monotonic() < operation.deadline)
            return current

        access = resolve()
        direct_policy = challenge._policy()
        reason = "private_review_revision_mismatch"
        b = access.run
        _require(access.integrated_tree == b.snapshot_tree_sha)
        _require(repo == blind._STUDY_SOURCE / "snapshot.git")

        def check_recipient():
            _require(challenge.app.state.ordinary_review_browser is browser
                     and operation.recipient is recipient and current_stamp() == operation.predecessor
                     and operation.challenge is challenge and operation.decisions == decisions
                     and browser.host.pins is challenge.pins
                     and browser.host._pair()[1].handle is operation.reviewer
                     and recipient.actor_id == browser.host.release.reviewer.github_id
                     and browser.host.identity.current(recipient)
                     and enrollment.private_review_preflight(challenge.app) == "case_and_live_standing_required")

        if preview:
            check_recipient()
            browser.check_conformance(operation, recipient)

        # Verify the running image and both fixed, read-only stores before
        # touching the case. Recheck after projection while bytes are private.
        blind._study_source(b.commit_sha, b.snapshot_tree_sha)

        def checked_project(access, record, reservation):
            nonlocal reason
            reason = "private_draft_digest_mismatch"
            _require(review_artifact_identity(record)["report_artifact_digest"] == challenge.draft_sha256)
            if preview:
                browser.check_conformance(operation, recipient)
            reason = "private_freeze_unverified" if freeze else "private_evidence_unverified"
            if freeze:
                result = _freeze(access, record, reservation, direct_policy)
            else:
                result = _project(access, record, reservation, repo=repo, decisions=decisions,
                                  direct_policy=direct_policy, export=export)
                if preview:
                    # Buffer escaped HTML in custody before the final locked
                    # rejoin. Never enqueue a display or persist its contents.
                    result = screen.render(result).encode("utf-8")
            blind._study_source(b.commit_sha, b.snapshot_tree_sha)
            reason = "private_draft_changed"
            return result

        def finalize(result):
            nonlocal reason
            reason = "private_disclosure_denied"
            guard = browser.finalizing(operation) if preview else nullcontext()
            with guard, enrollment._decision_boundary(challenge.pins) as transaction:
                transaction.limit(access.expires_at)
                _require(resolve() == access)
                if freeze:
                    frozen = enrollment._Frozen(challenge, blind._sha(result["inventory.json"]),
                                                repo.resolve(strict=True), current_stamp())
                    return frozen, result
                grant = transaction.authorized(challenge.purpose, enrollment._review_scope(access))
                sessions.commit_worksheet(transaction.cursor, grant.grant_id, access.decisions_sha256)

                def disclosure():
                    if preview:
                        # Bound the fresh recipient proof through tx.finish,
                        # even when the original session pair remains live.
                        transaction.operation_until = min(operation.deadline, monotonic() + 15)
                        check_recipient()
                    return resolve()

                challenge._lifecycle.finish_preview(disclosure, access, deadline=challenge._within_window)
                return result

        reason = "private_reservation_unverified"
        return custody._read_under_access(challenge.store, resolve=resolve, project=checked_project,
                                          finalize=finalize)
    except Exception:
        if type(challenge) is enrollment._Challenge:
            challenge.revoke()
        raise PermissionError(reason) from None


def freeze_case(challenge, *, token, credential, repo: Path):
    """Separate freeze-only authorization. Reveal no observations or predictions."""
    return _authorized_read(challenge, token, credential, repo, freeze=True)


def preview_conformance(operation, *, recipient, token, credential):
    """Return the one-use browser document only after the worksheet commits."""
    return _authorized_read(
        operation.challenge, token, credential, blind._STUDY_SOURCE / "snapshot.git",
        freeze=False, decisions=operation.decisions, operation=operation, recipient=recipient,
    )


def export_specialist_origin(challenge, *, token, credential, repo: Path, decisions: Path):
    """One signed, excluded-case origin disclosure after blind commitments."""
    return _authorized_read(
        challenge, token, credential, repo, freeze=False, export=True,
        decisions=decisions,
    )
