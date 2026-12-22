"""Private controlled-verification.v1 qualification. No signer, registration or activation.

A local technical freeze is reproducible without a principal. A separately
authenticated natural record and custody event binding that exact freeze are
mandatory *before* the one-way opening. Never take a verifier from a request.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from nico import declared_python_comparison_v2 as c
from nico import declared_python_readers_v2 as readers

NATURAL = "d865284a92700df449d518b9d4fd07e746d33ba92a73ee228d56dbed73a906a1"
INDEX = "b78c4be112d35f36ddbe596e9e4cd0146816d5a619e3e826e61ae57313fedd5b"
OPEN = "10de74991d125dea0d8df2f76b523b02ad3d505399e192c95c591ca5993d1e28"
SOURCE_COMMITMENT = "04297ae46ec68a81a97096d31a4fb3f50016d2a2d05be98e0ba29b0a94cb0d21"
ORACLE_COMMITMENT = "8b50a3754b82df678faf1ebc36885bc51cd0c8825015c7b9308219da1168a436"
OPEN_ROLES = c.ROLES[:-1]
SCOPE = dict(repository=c.REPOSITORY, policy=c.POLICY, profile=c.PROFILE)


def evaluator_digest():
    # Include protected replay as well as the offline readers. Custody adapters
    # are provisioned separately and never select the code to be measured.
    files = (Path(__file__).name, "declared_python_policy_v1.py", "declared_python_policy_v2.py",
             "ordinary_score_inputs.py", "ordinary_workflow_receipt.py")
    pins = {name: c.digest(Path(__file__).with_name(name).read_bytes()) for name in files}
    return c.digest(c.encode([SCOPE, readers.readers(), pins]))


@dataclass(frozen=True, slots=True, repr=False)
class Inputs:
    store: Path
    capture: bytes
    index: bytes
    expectations: bytes


def _natural(capture):
    # Prospective sites in the capture authorization. Never train an oracle
    # from the collector's output or the old unsigned development projection.
    expected = [dict(id=key, outcome="pass", direct_lines=lines, uncertain_lines=[], dynamic_lines=[])
                for key, lines in zip(c.RULES, ([], [10], [8], [20]), strict=True)]
    source, witness = capture["source_files"]
    c.require((capture["repository"], capture["commit"], capture["tree"]) ==
              (c.REPOSITORY, readers.BASE, readers.TREE)
              and capture["assessment_started"] is capture["release_qualification"] is False
              and source["path"] == readers.SOURCE and witness["path"] == readers.WITNESS
              and witness["sha256"] == readers.measure.direct.boundary.POLICY_SHA256
              and readers._canonical(capture["observations"]) == expected, "unexpected capture")
    return dict(commit_sha=readers.BASE, tree_sha=readers.TREE, source_blob=source["git_blob"],
                source_sha256=source["sha256"], witness_blob=witness["git_blob"],
                origin="natural", evidence_sha256=NATURAL, expected=expected)


def _open_inputs(inputs):
    natural = c.document(inputs.capture, NATURAL)
    index = c.document(inputs.index, INDEX)
    oracle = c.document(inputs.expectations, OPEN)
    c.require(index["base"] == readers.BASE and index["policy"] == c.POLICY
              and index["profile"] == oracle["profile"] == c.PROFILE
              and index["holdout_commitment_sha256"] == SOURCE_COMMITMENT
              and oracle["reserved_sites_commitment_sha256"] == ORACLE_COMMITMENT
              and oracle["stage"] == "oracle-frozen-before-checkers", "wrong plan")
    by_role = {"conforming": _natural(natural)}
    for role, row in zip(OPEN_ROLES[1:], index["controlled_development"], strict=True):
        expected = oracle["controlled_development"][role]
        c.require(row["role"] == role and expected["path"] == readers.SOURCE
                  and all(expected[k] == row[k] for k in ("commit_sha", "tree_sha", "source_sha256")),
                  "frozen sites attached to a different source")
        by_role[role] = dict(row, expected=expected["rules"], evidence_sha256=c.digest(c.encode([row, expected])))
    return by_role


def _verified_source(store, case, base):
    source, inventory = readers.read_source(store, case, base)
    identity = dict(source.identity, evidence_sha256=case["evidence_sha256"])
    return readers.Source(source.data, source.modules, identity), inventory


def _prepare(inputs, frozen_at):
    """No reader is executed. Only these four immutable inputs may be opened here."""
    c.require(datetime.fromisoformat(c.document(inputs.capture, NATURAL)["capture_utc"])
              <= frozen_at <= datetime.now(UTC), "invalid freeze time")
    cases, sources, base = {}, {}, None
    for role, case in _open_inputs(inputs).items():
        source, inventory = _verified_source(inputs.store, case, base)
        if role == "conforming":
            base = inventory
        sources[role] = source
        cases[role] = dict(source.identity, expected=case["expected"])
    c.population(cases, OPEN_ROLES)
    plan = dict(SCOPE, **readers.readers(), evaluator_sha256=evaluator_digest(),
                capture_sha256=NATURAL, index_sha256=INDEX, expected_sha256=OPEN,
                frozen_at=c.stamp(frozen_at), cases=cases, reserved=dict(
                    origin=c.CONTROLLED, source_commitment_sha256=SOURCE_COMMITMENT,
                    oracle_commitment_sha256=ORACLE_COMMITMENT))
    return plan, sources, base


def freeze(inputs):
    """Technical freeze only. The holdout is represented exclusively by commitments."""
    return c.encode(_prepare(inputs, datetime.now(UTC))[0])


def _replay(inputs, raw, pin):
    c.require(c.identifier(pin), "missing plan pin")
    plan = c.document(raw, pin)
    canonical, sources, base = _prepare(inputs, c.utc(plan["frozen_at"]))
    c.require(raw == c.encode(canonical), "plan, runtime, readers or source changed")
    return plan, sources, base


def _evaluate(cases, sources, roles):
    rows = {role: readers.evaluate(sources[role]) for role in roles}
    decisions = c.compare(cases, rows, roles)
    return dict(cases=rows, dispositions_per_reader=decisions,
                site_sets_per_reader=decisions * len(c.SITES))


def check_open(inputs, raw, pin):
    """Diagnostics only. This output cannot be supplied to qualify()."""
    plan, sources, _ = _replay(inputs, raw, pin)
    return c.encode(dict(SCOPE, plan_sha256=pin, reader_sha256=plan["reader_sha256"],
                         phase="open_diagnostic", qualified=False, assessment_started=False,
                         **_evaluate(plan["cases"], sources, OPEN_ROLES)))


@dataclass(frozen=True, slots=True)
class VerifiedEvent:
    """Returned only by the release's verifier of a signed, archived event."""
    principal: str
    recorded_at: datetime
    claims: dict


class Custody(Protocol):
    """Adapter to an existing authorized evidence owner. No new signing format.

    authenticate must verify original signed bytes, identity, purpose, grant,
    revocation, timestamps and custody order. Only release code supplies it.
    The authenticated principal must already be authorized for each event.
    open_once must enforce non-disclosure and single use across all releases
    of this commitment. Decode the existing salted opening without guessing its
    format. An acceptance signature must bind the verified opening projection.
    """
    def authenticate(self, signed: bytes) -> VerifiedEvent: ...
    def open_once(self, release_sha256: str) -> tuple[bytes, bytes]: ...
    def source_identity(self, original_salted_preimage: bytes) -> dict: ...


@dataclass(frozen=True, slots=True, repr=False)
class Evidence:
    natural_signature: bytes
    freeze_receipt: bytes
    release_receipt: bytes


@dataclass(frozen=True, slots=True, repr=False)
class Retained:
    capture: bytes
    index: bytes
    expectations: bytes
    plan: bytes
    plan_sha256: str
    events: Evidence
    result: bytes
    result_sha256: str
    acceptance: bytes


# These are not injectable through intake, environment variables or the case store.
_CUSTODY: Custody | None = None
_RETAINED: Retained | None = None


def _event(custody, receipt, purpose, **claims):
    c.require(custody is not None and custody is _CUSTODY, "custodian unavailable")
    c.require(type(receipt) is bytes and 0 < len(receipt) <= 262144, "missing custody record")
    verified = custody.authenticate(receipt)
    c.require(type(verified) is VerifiedEvent and type(verified.principal) is str
              and verified.principal.strip() and c.stamp(verified.recorded_at)
              and verified.recorded_at <= datetime.now(UTC)
              and c.encode(verified.claims) == c.encode(dict(SCOPE, purpose=purpose, **claims)),
              "wrong evidence custody scope")
    return verified.recorded_at


def _chronology(custody, evidence, plan, pin):
    c.require(type(evidence) is Evidence and c.identifier(pin), "missing custody chain")
    capture = plan["cases"]["conforming"]
    signed = _event(custody, evidence.natural_signature, "natural_source_only", capture_sha256=NATURAL,
                    commit_sha=readers.BASE, tree_sha=readers.TREE, source_sha256=capture["source_sha256"],
                    witness_blob=capture["witness_blob"])
    binding = dict(plan_sha256=pin, natural_attestation_sha256=c.digest(evidence.natural_signature))
    frozen = _event(custody, evidence.freeze_receipt, "qualification_freeze", **binding)
    released = _event(custody, evidence.release_receipt, "first_reserved_release", **binding,
                      freeze_sha256=c.digest(evidence.freeze_receipt), **plan["reserved"])
    c.require(datetime.fromisoformat("2026-12-14T23:49:40.268533+00:00") <= signed <= frozen
              and c.utc(plan["frozen_at"]) <= frozen < released, "premature disclosure")
    return dict(binding, freeze_sha256=c.digest(evidence.freeze_receipt),
                release_sha256=c.digest(evidence.release_receipt),
                readers_frozen_at=c.stamp(frozen), reserved_revealed_at=c.stamp(released))


def _opening(custody, chain, store, base):
    # Check the actual preimages, never a supplied hash of the withheld case.
    source_raw, oracle_raw = custody.open_once(chain["release_sha256"])
    c.require(type(source_raw) is bytes and 0 < len(source_raw) <= 262144
              and c.digest(source_raw) == SOURCE_COMMITMENT, "source commitment mismatch")
    oracle = c.document(oracle_raw, ORACLE_COMMITMENT)
    c.require(oracle["profile"] == c.PROFILE and oracle["stage"] == "oracle-frozen-before-checkers",
              "wrong oracle")
    case = custody.source_identity(source_raw)
    reserved = oracle["case"]
    c.require(case["origin"] == c.CONTROLLED and reserved["path"] == readers.SOURCE
              and all(case[k] == reserved[k] for k in ("commit_sha", "tree_sha", "source_sha256")),
              "oracle/source mismatch")
    case = dict(case, evidence_sha256=SOURCE_COMMITMENT)
    source, _ = _verified_source(store, case, base)
    return source, dict(source.identity, expected=c.sites(reserved["rules"]))


def qualify(inputs: Inputs, raw: bytes, pin: str, evidence: Evidence):
    """Private single opening. No result files or recorded reader output as inputs."""
    plan, sources, base = _replay(inputs, raw, pin)
    custody = _CUSTODY
    chain = _chronology(custody, evidence, plan, pin)
    c.require(custody is _CUSTODY and evaluator_digest() == plan["evaluator_sha256"], "freeze changed")
    holdout, oracle = _opening(custody, chain, inputs.store, base)
    cases = dict(plan["cases"], holdout=oracle)
    c.population(cases)
    result = _evaluate(cases, dict(sources, holdout=holdout), c.ROLES)
    c.require(custody is _CUSTODY and evaluator_digest() == plan["evaluator_sha256"], "reader drift")
    return c.encode(dict(SCOPE, **chain, runtime=plan["runtime"], reader_sha256=plan["reader_sha256"],
                         evaluator_sha256=plan["evaluator_sha256"], completed_at=c.stamp(datetime.now(UTC)),
                         reserved_case=oracle, **result))


def _check_archive_cases(archive, cases):
    # Replay the original capture and frozen oracle, not just their hash labels.
    for role, expected in _open_inputs(archive).items():
        actual = cases[role]
        c.require(all(actual[key] == expected[key] for key in
                      ("commit_sha", "tree_sha", "source_blob", "source_sha256", "witness_blob",
                       "origin", "evidence_sha256", "expected")), "archived case changed")
    m = readers.measure
    required = {readers.SOURCE, readers.WITNESS, "nico/__init__.py", *(r["target"] for r in readers.rules())}
    for case in cases.values():
        members = case["members"]
        c.require(set(members) == required
                  and all(set(p) == {"blob", "sha256"} and c.identifier(p["blob"], 40)
                          and c.identifier(p["sha256"]) for p in members.values())
                  and members[readers.SOURCE] == dict(blob=case["source_blob"], sha256=case["source_sha256"])
                  and case["witness_blob"] == m.scope._WITNESS_BLOB
                  and members[readers.WITNESS]["sha256"] == m.direct.boundary.POLICY_SHA256
                  and members[readers.WITNESS]["blob"] == m.scope._WITNESS_BLOB
                  and all(members[p] == cases["conforming"]["members"][p] for p in required - {readers.SOURCE}),
                  "archived member changed")


def current_qualification() -> str | None:
    """Recheck an authenticated archive, without opening the held-out source again."""
    custody, archive = _CUSTODY, _RETAINED
    if custody is None or type(archive) is not Retained:
        return None
    try:
        c.require(c.identifier(archive.plan_sha256) and c.identifier(archive.result_sha256), "missing pin")
        plan = c.document(archive.plan, archive.plan_sha256)
        result = c.document(archive.result, archive.result_sha256)
        c.require(c.encode(plan) == archive.plan and c.encode(result) == archive.result,
                  "noncanonical archive")
        chain = _chronology(custody, archive.events, plan, archive.plan_sha256)
        # An authenticated custodian must bind the decoded projection to BOTH
        # original preimages. Never install the controlled sources on the host.
        accepted = _event(custody, archive.acceptance, "qualification_result",
                          result_sha256=archive.result_sha256, source_commitment_sha256=SOURCE_COMMITMENT,
                          oracle_commitment_sha256=ORACLE_COMMITMENT,
                          reserved_projection_sha256=c.digest(c.encode(result["reserved_case"])), **chain)
        c.require(all(plan[k] == result[k] == v for k, v in SCOPE.items())
                  and all(result[k] == v for k, v in chain.items())
                  and all(plan[k] == v for k, v in readers.readers().items())
                  and plan["runtime"] == result["runtime"] and plan["reader_sha256"] == result["reader_sha256"]
                  and plan["evaluator_sha256"] == result["evaluator_sha256"] == evaluator_digest()
                  and (plan["capture_sha256"], plan["index_sha256"], plan["expected_sha256"]) == (NATURAL, INDEX, OPEN)
                  and plan["reserved"] == dict(origin=c.CONTROLLED, source_commitment_sha256=SOURCE_COMMITMENT,
                                               oracle_commitment_sha256=ORACLE_COMMITMENT)
                  and c.utc(chain["reserved_revealed_at"]) <= c.utc(result["completed_at"]) <= accepted,
                  "stale qualification")
        cases = dict(plan["cases"], holdout=result["reserved_case"])
        _check_archive_cases(archive, cases)
        c.require(set(plan["cases"]) == set(OPEN_ROLES) and cases["holdout"]["evidence_sha256"] == SOURCE_COMMITMENT
                  and type(result["dispositions_per_reader"]) is type(result["site_sets_per_reader"]) is int
                  and c.compare(cases, result["cases"]) == result["dispositions_per_reader"] == 20
                  and result["site_sets_per_reader"] == 60
                  and custody is _CUSTODY and archive is _RETAINED, "incomplete archive")
        return c.digest(c.encode([c.POLICY, archive.plan_sha256, archive.result_sha256,
                                  c.digest(archive.acceptance)]))
    except Exception:
        return None
