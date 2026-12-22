"""Release-owned v1 adapter and shared declared Python evidence replay.

No registration in the independent rubric registry. Only server code can
select a declaration and an exact run. Repository and report data never do.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
import re
from typing import TYPE_CHECKING

from nico import ordinary_score_inputs as inputs

if TYPE_CHECKING:
    from nico.exact_source_python_measurement_v1 import RunBinding
    from nico.self_serve_candidate.report_store import RequesterReportStore

VERSION = inputs.DECLARED_PYTHON
VERSIONS = inputs.DECLARED_VERSIONS
UNRESOLVED = "declared_rules_unresolved"
UNAVAILABLE = "declared_scope_unverified"


@dataclass(frozen=True, slots=True)
class Qualification:
    """Release-owned references to retained, authenticated first-party evaluations."""
    freeze: bytes
    freeze_sha256: str
    validation: bytes
    validation_sha256: str


@dataclass(frozen=True, slots=True, repr=False)
class Adoption:
    """An explicit release decision, provisioned before access to assessment results."""
    run: RunBinding
    git_store: Path
    report_store: RequesterReportStore
    owner: str
    declaration: bytes
    declaration_sha256: str
    inventory_sha256: str
    source_sha256: str
    qualification_sha256: str
    decision_sha256: str
    expires_at: datetime


# Separate deny-by-default gates. No loader, request flag or automatic fallback.
_QUALIFIED: Qualification | None = None
_ADOPTED: Adoption | None = None


def _require(ok):
    if not ok:
        raise ValueError("declared_python_policy_unverified")


def evaluator_digest():
    """Pin both readers and their shared declaration, evidence and scoring dependencies."""
    from nico import declared_python_measurement_v1 as m

    modules = (m, m.lexical, m.direct, m.direct.boundary, m.direct.evaluator, m.direct.projection,
               m.git, m.scope, m.scope.policy, inputs)
    hashes = {mod.__name__: sha256(Path(mod.__file__).read_bytes()).hexdigest() for mod in modules}
    hashes[__name__] = sha256(Path(__file__).read_bytes()).hexdigest()
    return inputs._digest([VERSION, hashes])


def _qualified(support):
    """Check the owner-pinned freeze and results, never a submitted approval flag."""
    from nico import declared_python_measurement_v1 as m
    from nico.ordinary_architecture_approval import _document, _instant

    _require(type(support) is Qualification)
    for raw, pin in ((support.freeze, support.freeze_sha256), (support.validation, support.validation_sha256)):
        _require(type(raw) is bytes and 0 < len(raw) <= 65536 and sha256(raw).hexdigest() == pin)
    plan, result = _document(support.freeze), _document(support.validation)
    roles = {"conforming", "forbidden", "missing_required", "uncertain", "holdout"}
    _require(plan["version"] == VERSION and plan["repository"] == m.git._NICO
             and plan["population_sha256"] == m.population(m.scope._local_scan_scope()[1])
             and plan["evaluator_sha256"] == evaluator_digest()
             and result["freeze_sha256"] == support.freeze_sha256
             and _instant(plan["frozen_at"]) < _instant(result["evaluated_at"]) <= datetime.now(UTC)
             and set(plan["cases"]) == set(result["cases"]) == roles)
    sources, records = set(), set()
    for role, case in plan["cases"].items():
        row = result["cases"][role]
        expected = case["expected"]
        _require(len(expected) == 4 and set(expected) <= {"pass", "violation", "unresolved"}
                 and row["primary"] == row["countercheck"] == expected
                 and inputs._hash(row["primary_sites_sha256"])
                 and row["primary_sites_sha256"] == row["countercheck_sites_sha256"]
                 and inputs._hash(row["evidence_sha256"]) and row["evidence_sha256"] not in records
                 and inputs._hash(case["source_sha256"]) and case["source_sha256"] not in sources
                 and all(m.git._oid(case[k]) for k in ("commit_sha", "tree_sha", "source_blob"))
                 and case["witness_blob"] == m.scope._WITNESS_BLOB)
        if role == "conforming":
            _require(expected == ["pass"] * 4)
        elif role == "forbidden":
            _require(expected[0] == "violation")
        elif role == "missing_required":
            _require("violation" in expected[1:] and row["complete"] is True)
        elif role == "uncertain":
            _require("unresolved" in expected)
        else:
            _require(case["source_blob"] != "ba6a0b269176f601994002e47827e3379443884a"
                     and case["untouched"] is True)
        sources.add(case["source_sha256"])
        records.add(row["evidence_sha256"])
    _require(len({row["source_blob"] for row in plan["cases"].values()}) == len(roles))
    return inputs._digest([VERSION, support.freeze_sha256, support.validation_sha256])


def _release(version):
    from nico import declared_python_policy_v2 as v2

    _require(version in VERSIONS)
    return (_ADOPTED, _QUALIFIED) if version == VERSION else (v2._ADOPTED, v2._VERIFY_DECISION)


def _version(selected):
    return VERSION if type(selected) is Adoption else inputs.DECLARED_V2


def _current(selected):
    from nico import declared_python_policy_v2 as v2

    if type(selected) is v2.Adoption:
        return v2.current(selected)
    support = _QUALIFIED
    _require(type(selected) is Adoption and selected is _ADOPTED
             and _qualified(support) == selected.qualification_sha256)
    rules = _rules(selected, "v1")
    _require(selected is _ADOPTED and support is _QUALIFIED and datetime.now(UTC) < selected.expires_at)
    return rules


def _rules(selected, policy_version):
    from nico import declared_python_measurement_v1 as m
    from nico.exact_source_python_measurement_v1 import RunBinding

    _require(type(selected.run) is RunBinding and selected.run.repository == m.git._NICO
             and selected.expires_at.tzinfo is UTC and datetime.now(UTC) < selected.expires_at
             and re.fullmatch("github:[1-9][0-9]*", selected.owner)
             and all(inputs._hash(v) for v in (selected.decision_sha256, selected.source_sha256,
                                               selected.inventory_sha256, selected.declaration_sha256)))
    document = selected.declaration
    _require(type(document) is bytes and 0 < len(document) <= 65536
             and sha256(document).hexdigest() == selected.declaration_sha256
             and m.scope._scope(document)["policy_version"] == policy_version)
    # The release pins the original first-party bytes. Never claim a reviewer
    # signature or call the independent study/evaluator registration path.
    _, rules = m.scope.policy._declaration(
        document, selected.declaration_sha256, selected.owner, selected.run.repository,
        selected.run.commit_sha, selected.run.snapshot_tree_sha, selected.expires_at)
    m.population(rules)
    return rules


def _run(selected, context, receipt, *, scored):
    run = selected.run
    identity = receipt["identity"]
    _require(all(type(v) is str and v.strip() and context.get(k) == v for k, v in asdict(run).items()
                 if k != "snapshot_tree_sha")
             and all(identity[k] == getattr(run, k) for k in ("repository", "run_id", "customer_id",
                                                             "project_id", "commit_sha"))
             and identity["tree_sha"] == run.snapshot_tree_sha
             and inputs._bound_stages(context["prior_stage_results"], identity,
                                      run.evidence_ledger_id, scored=scored))


def _replay(selected, context, repo, receipt, *, scored):
    from nico import declared_python_measurement_v1 as m

    rules = _current(selected)
    _require(receipt is not None and "architecture_approval" not in repo)
    _run(selected, context, receipt, scored=scored)
    run = selected.run
    m.git._receipt(receipt, run.commit_sha, run.snapshot_tree_sha)
    binding = receipt["facts"]["imports"]
    _require(binding["inventory_sha256"] == selected.inventory_sha256)
    evidence = m.direct.projection.evaluation_input(receipt, repo, context)
    _require(evidence is not None)
    inventory = m.git.read_inventory(selected.git_store, run.commit_sha, run.snapshot_tree_sha)
    m.git._protected_targets(evidence, *m.git._reproduce(selected.git_store, inventory, receipt))
    _, python, _ = m.direct.evaluator._verified_input(evidence)
    raw, pins = m.members(selected.git_store, inventory, rules, python, binding)
    _require(pins[m.SOURCE]["sha256"] == selected.source_sha256)
    observed = m.observe(raw, selected.source_sha256, rules, python, protected=(evidence, inventory))
    version = _version(selected)
    deployment = {}
    if version == inputs.DECLARED_V2:
        evaluator = selected.evaluator_sha256
        deployment = dict(deployed_commit_sha=selected.deployed_commit_sha,
                          deployed_tree_sha=selected.deployed_tree_sha, request_sha256=selected.request_sha256)
    else:
        evaluator = evaluator_digest()
    _require(_current(selected) == rules)
    # Only a reconciled observation can supply a number. No client field is
    # accepted for these gates. Reproduction above established scope and pins.
    score = m.measure(observed["rules"], qualified=True, adopted=True, scope_verified=True,
                      current=True, reconciled=not observed["disagreements"]
                      and observed["checks"][0] == observed["checks"][1] is not None)
    result = dict(
        version=version, assurance="first_party", source=m.SOURCE, members=pins,
        identity=receipt["identity"], evidence_ledger_id=run.evidence_ledger_id,
        receipt_sha256=receipt["digest"], inventory_sha256=selected.inventory_sha256,
        declaration_sha256=selected.declaration_sha256, population_sha256=m.population(rules),
        owner=selected.owner, decision_sha256=selected.decision_sha256,
        qualification_sha256=selected.qualification_sha256, evaluator_sha256=evaluator,
        evaluator_version=version, **deployment, witness=m.scope._WITNESS, witness_lines=list(m.WITNESS_LINES),
        score=None if score is None else int(score), **observed)
    return dict(result, digest=inputs._digest(result))


def _proof(receipt, record, version=VERSION):
    _require(record is None or record["version"] == version)
    value = record["score"] if record else None
    reasons = [] if value is not None else [UNRESOLVED if record else UNAVAILABLE]
    if receipt is None:
        reasons.insert(0, "architecture_receipt_untrusted")
    return dict(inputs._provenance(version, receipt, value, reasons), declared_measurement=record)


def scoring_input(context, repo, receipt):
    matches = [(version, selected) for version in VERSIONS
               if (selected := _release(version)[0]) is not None and selected.run.run_id == context.get("run_id")]
    if not matches or "architecture_approval" in repo:
        return None
    if len(matches) != 1:
        return _proof(receipt, None, inputs.DECLARED_V2)
    (version, selected), = matches
    try:
        _require(_version(selected) == version)
        record = _replay(selected, context, repo, receipt, scored=False)
    except Exception:
        # As on the independent route, missing or stale evidence cannot take
        # the other five controls down or fall through to a different grade.
        record = None
    return _proof(receipt, record, version)


def current_input(context, repo, receipt, proof):
    try:
        selected, _ = _release(proof["version"])
        if (selected is None or _version(selected) != proof["version"] or receipt is None or receipt["status"] != "verified"
                or "architecture_approval" in repo or not valid_record(proof, receipt["identity"])):
            return False
        _run(selected, context, receipt, scored=False)
        _current(selected)
        record = proof["declared_measurement"]
        if proof["version"] == inputs.DECLARED_V2:
            evaluator = selected.evaluator_sha256
            _require(record["deployed_commit_sha"] == selected.deployed_commit_sha
                     and record["deployed_tree_sha"] == selected.deployed_tree_sha
                     and record["request_sha256"] == selected.request_sha256)
        else:
            evaluator = evaluator_digest()
        return (record is not None and record["identity"] == receipt["identity"]
                and record["receipt_sha256"] == receipt["digest"]
                and record["evidence_ledger_id"] == selected.run.evidence_ledger_id
                and record["evaluator_sha256"] == evaluator
                and record["members"][record["source"]]["sha256"] == selected.source_sha256
                and all(record[k] == getattr(selected, k) for k in ("decision_sha256", "declaration_sha256",
                            "qualification_sha256", "inventory_sha256", "owner")))
    except Exception:
        return False


def workflow_matches(receipt, version=VERSION):
    """Reproduce the complete v3 workflow input from the exact Git objects."""
    from nico import ordinary_workflow_receipt as workflow
    from scripts import ordinary_architecture_origins as git

    try:
        selected, _ = _release(version)
        _require(_version(selected) == version)
        _current(selected)
        run = selected.run
        identity = receipt["identity"]
        _require(receipt["status"] == "verified" and identity["tree_sha"] == run.snapshot_tree_sha
                 and all(identity[k] == getattr(run, k) for k in ("commit_sha", "run_id", "repository",
                                                                 "customer_id", "project_id")))
        inventory = git.read_inventory(selected.git_store, run.commit_sha, run.snapshot_tree_sha)
        _require(git.inventory_digest(inventory) == selected.inventory_sha256)
        paths = {p for p in inventory if workflow.workflow_path(p) and inventory[p][0] != "040000"}
        _require(0 < len(paths) == receipt["observed"] <= workflow.MAX_WORKFLOW_FILES)
        files = dict(git.read_members(selected.git_store, inventory, paths, max_bytes=workflow.MAX_WORKFLOW_BYTES))
        entries = [dict(path=p, type="blob", mode=inventory[p][0], sha=inventory[p][1], size=len(files[p]))
                   for p in sorted(paths)]
        reproduced = workflow.build_receipt(identity, entries, True, files)
        _current(selected)
        return git._encode(reproduced) == git._encode(receipt)
    except Exception:
        return False


def valid_record(proof, marker):
    """Validate a retained projection without making its contents authoritative."""
    from nico import declared_python_measurement_v1 as m

    record = proof["declared_measurement"]
    version = proof["version"]
    if version not in VERSIONS or set(proof) != set(_proof(None, None)):
        return False
    if record is None:
        reasons = ([UNAVAILABLE] if proof["receipt_sha256"] is not None
                   else ["architecture_receipt_untrusted", UNAVAILABLE])
        return proof["accepted_score"] is None and proof["reasons"] == reasons
    deployment = {"deployed_commit_sha", "deployed_tree_sha"}
    if version == inputs.DECLARED_V2:
        from nico.declared_python_policy_v2 import valid_request

        if not valid_request(record.get("request_sha256")) or any(not m.git._oid(record.get(k)) for k in deployment):
            return False
    elif deployment.intersection(record) or "request_sha256" in record:
        return False
    _, rules = m.scope._local_scan_scope()
    identity = record["identity"]
    fields = ("declaration_sha256", "inventory_sha256", "qualification_sha256", "decision_sha256",
              "evaluator_sha256", "receipt_sha256")
    if (record["digest"] != inputs._digest({k: v for k, v in record.items() if k != "digest"})
            or proof["receipt_status"] != "verified" or record["assurance"] != "first_party"
            or record["version"] != version or record["evaluator_version"] != version
            or any(not inputs._hash(record[k]) for k in fields)
            or not re.fullmatch("github:[1-9][0-9]*", record["owner"]) or not record["evidence_ledger_id"]
            or record["receipt_sha256"] != proof["receipt_sha256"]
            or record["population_sha256"] != m.population(rules)
            or identity["repository"] != m.git._NICO
            or any(marker[k] != identity[k] for k in ("repository", "run_id", "commit_sha", "snapshot_id", "tree_sha"))
            or record["witness"] != m.scope._WITNESS or record["witness_lines"] != list(m.WITNESS_LINES)
            or record["source"] != m.SOURCE or len(record["rules"]) != 4):
        return False
    pins = record["members"]
    if (set(pins) != {m.SOURCE, m.scope._WITNESS, "nico/__init__.py", *(r["target"] for r in rules)}
            or pins[m.scope._WITNESS] != dict(blob=m.scope._WITNESS_BLOB, sha256=m.direct.boundary.POLICY_SHA256)
            or any(not inputs._hash(pin["sha256"]) or not re.fullmatch("[a-f0-9]{40}", pin["blob"])
                   or not pin["blob"].strip("0") for pin in pins.values())):
        return False
    for row, rule in zip(record["rules"], rules, strict=True):
        lines, reason = row["lines"], row["reason"]
        if (row["rule"] != rule["rule"] or type(lines) is not list or lines != sorted(set(lines))
                or any(type(line) is not int or line < 1 for line in lines)):
            return False
        if reason in ("present", "absent"):
            if bool(lines) != (reason == "present"):
                return False
            expected = "pass" if bool(lines) == (rule["obligation"] == "require") else "violation"
        elif reason in ("ambiguous", "dynamic", "missing", "stale", "disagreement"):
            expected = "unresolved"
        else:
            return False
        if row["outcome"] != expected:
            return False
    disagreement = [r["rule"] for r in record["rules"] if r["reason"] == "disagreement"]
    totals = m.counts(record["rules"])
    checks = record["checks"]
    if (any(type(record[k]) is not type(v) or inputs._digest(record[k]) != inputs._digest(v)
            for k, v in totals.items()) or len(checks) != 2 or record["disagreements"] != disagreement
            or any(c is not None and not inputs._hash(c) for c in checks)
            or (not disagreement and checks[0] != checks[1])):
        return False
    score = record["score"]
    expected = None
    if totals["verified"] == 4:
        if not inputs._hash(checks[0]) or checks[0] != checks[1]:
            return False
        expected = 25 * totals["counts"]["pass"]
    return (type(score) is type(expected) and score == expected and proof["accepted_score"] == score
            and proof["reasons"] == ([UNRESOLVED] if score is None else []))


def verify_stage(proof, receipt, repo, stages):
    record = proof["declared_measurement"]
    _require("architecture_approval" not in repo)
    if record is None:
        return
    identity, ledger = record["identity"], record["evidence_ledger_id"]
    _require(identity == receipt["identity"] and inputs._bound_stages(stages, identity, ledger, scored=True)
             and receipt["facts"]["imports"]["inventory_sha256"] == record["inventory_sha256"]
             and repo.get("evidence_id") and repo.get("evidence_ledger_id", ledger) == ledger
             and repo.get("commit_sha", identity["commit_sha"]) == identity["commit_sha"]
             and inputs.ARCHITECTURE_RECEIPT == receipt["version"])


def report_record(context, *, report=None):
    """Fresh replay for both editions and the final write. Never regrade an archived PDF."""
    stages = context.get("prior_stage_results") or {}
    assessment = stages.get("evidence_reconciliation_and_scoring", {}).get("assessment") or {}
    proofs = [s.get("score_input_provenance") for s in assessment.get("sections") or ()
              if isinstance(s, dict) and s.get("id") == "architecture_debt"]
    if not any(isinstance(p, dict) and p.get("version") in VERSIONS for p in proofs):
        return None
    inputs.validate_stage_projection(assessment, stages)
    # An honest abstention still permits the five-control draft. The live
    # issuer separately requires seven and a non-null, freshly replayed record.
    if len(proofs) == 1 and proofs[0]["declared_measurement"] is None:
        _require(report is None and proofs[0]["accepted_score"] is None)
        return None
    version = proofs[0]["version"]
    selected, support = _release(version)
    repo = stages["repository_and_delivery_evidence"]["repository_evidence"]
    receipt = repo["architecture_receipt"]
    _require(_version(selected) == version)
    actual = _replay(selected, context, repo, receipt, scored=True)
    _require(len(proofs) == 1 and inputs._digest(proofs[0]) == inputs._digest(_proof(receipt, actual, version)))
    delivery = next(s["score_input_provenance"] for s in assessment["sections"]
                    if s["id"] == "velocity_complexity")
    if delivery["ci_score"] is not None:
        _require(workflow_matches(repo["workflow_receipt"], version))
    _current(selected)
    _require(support is _release(version)[1])
    if report is not None:
        from nico.self_serve_candidate.report_store import RequesterReportStore, _ReportWrite

        # Preserve the existing issuer's final authorization on its own cursor,
        # after potentially blocking I/O and immediately before commit.
        _require(type(report) is _ReportWrite and report.cursor is not None
                 and report.store is selected.report_store and type(report.store) is RequesterReportStore
                 and report.store.pilot is False and report.store.dialect == "postgres"
                 and actual["score"] is not None and delivery["accepted_score"] is not None)
        deadline = min(selected.expires_at, report.valid_until or selected.expires_at)
        report.cursor.execute("SELECT clock_timestamp() < %s", (deadline,))
        _require(report.cursor.fetchone()[0] is True and report.authorize(report.cursor) is True
                 and selected is _release(version)[0] and support is _release(version)[1]
                 and datetime.now(UTC) < deadline)
    return actual
