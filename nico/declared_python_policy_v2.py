"""Disabled release boundary for first-party controlled Python qualification."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nico.comprehensive_run_store import ComprehensiveRunStore

from nico import declared_python_policy_v1 as shared
from nico import ordinary_score_inputs as inputs

VERSION = inputs.DECLARED_V2


@dataclass(frozen=True, slots=True, repr=False)
class Adoption(shared.Adoption):
    evaluator_sha256: str
    deployed_commit_sha: str
    deployed_tree_sha: str
    request_sha256: str
    intake_store: ComprehensiveRunStore


# No loader. Only release code may provision either of these. A verifier must
# authenticate the adoption decision against every field, including expiry,
# stores and exact run, then independently read back the running commit/tree.
_ADOPTED: Adoption | None = None
_VERIFY_DECISION: Callable[[Adoption], tuple[str, str] | None] | None = None


def valid_request(value):
    return type(value) is str and value.startswith("sha256:") and inputs._hash(value[7:])


def _hold(selected):
    from nico.controlled_intake_v2 import Hold, Pins

    run = selected.run
    pins = Pins(tree_sha=run.snapshot_tree_sha, source_sha256=selected.source_sha256,
                deployment_commit=selected.deployed_commit_sha, deployment_tree=selected.deployed_tree_sha,
                qualification_sha256=selected.qualification_sha256, policy=VERSION)
    return Hold(run.run_id, run.evidence_ledger_id, run.repository, run.customer_id,
                run.project_id, run.commit_sha, pins, selected.request_sha256)


def _accepted(selected):
    """Scoring and edition issuance require a committed transition on this store."""
    from nico.controlled_intake_v2 import Approval, _FIELD

    hold = _hold(selected)
    approval = Approval(hold, selected.decision_sha256, selected.deployed_commit_sha,
                        selected.deployed_tree_sha, selected.expires_at)
    row = selected.intake_store.load_public_intake(hold.run_id)
    return (row is not None and row["status"] == "accepted" and row["attempt_count"] == 1
            and row["request_sha256"] == hold.request_sha256 and row["accepted_commit_sha"] == hold.commit_sha
            and row["payload"].get(_FIELD) == {**asdict(approval), "expires_at": selected.expires_at.isoformat()})


def current(selected, *, before_start=False):
    from nico import declared_python_measurement_v1 as m
    from nico import declared_python_qualification_v2 as qualification
    from nico.exact_source_python_measurement_v1 import RunBinding

    verify = _VERIFY_DECISION
    shared._require(type(selected) is Adoption and selected is _ADOPTED and verify is not None
                    and type(selected.run) is RunBinding
                    and all(m.git._oid(v) for v in (selected.deployed_commit_sha, selected.deployed_tree_sha,
                                                    selected.run.commit_sha, selected.run.snapshot_tree_sha))
                    and valid_request(selected.request_sha256)
                    and all(type(v) is str and v.strip() for v in asdict(selected.run).values())
                    and inputs._hash(selected.qualification_sha256)
                    and inputs._hash(selected.evaluator_sha256)
                    and qualification.current_qualification() == selected.qualification_sha256
                    and qualification.evaluator_digest() == selected.evaluator_sha256
                    and verify(selected) == (selected.deployed_commit_sha, selected.deployed_tree_sha))
    shared._require(before_start or _accepted(selected))
    rules = shared._rules(selected, "v2")
    shared._require(selected is _ADOPTED and verify is _VERIFY_DECISION and datetime.now(UTC) < selected.expires_at)
    return rules


def verify_hold(hold, *, store=None):
    """Authenticate a matching reservation without starting a run or granting access."""
    selected = _ADOPTED
    if selected is None or store is None or selected.intake_store is not store:
        return None
    try:
        from nico import declared_python_measurement_v1 as m
        from nico.controlled_intake_v2 import Approval, Hold

        run = selected.run
        shared._require(type(hold) is Hold and _hold(selected) == hold)
        rules = current(selected, before_start=True)
        inventory = m.git.read_inventory(selected.git_store, run.commit_sha, run.snapshot_tree_sha)
        shared._require(m.git.inventory_digest(inventory) == selected.inventory_sha256
                        and inventory[m.scope._WITNESS] == ("100644", m.scope._WITNESS_BLOB))
        bodies = dict(m.git.read_members(selected.git_store, inventory, {m.SOURCE, m.scope._WITNESS},
                                         max_bytes=m.direct.MAX_SOURCE_BYTES))
        shared._require(sha256(bodies[m.SOURCE]).hexdigest() == selected.source_sha256
                        and sha256(bodies[m.scope._WITNESS]).hexdigest() == m.direct.boundary.POLICY_SHA256
                        and current(selected, before_start=True) == rules)
        return Approval(hold, selected.decision_sha256, selected.deployed_commit_sha,
                        selected.deployed_tree_sha, selected.expires_at)
    except Exception:
        return None
