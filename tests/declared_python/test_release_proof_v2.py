"""Boundary tests for v2 proof. These are not seal or assessment evidence."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from nico.controlled_intake_v2 import Hold, Pins, POLICY
from nico.self_serve_candidate import declared_python_proof_v2 as proof


class Proof(unittest.TestCase):
    def setUp(self):
        pins = Pins("1"*40, "2"*64, "3"*40, "4"*40, "5"*64)
        self.hold = Hold("run", "ledger", "BoneManTGRM/NICO", "customer", "project",
                         "6"*40, pins, "sha256:" + "7"*64)
        self.workflow = dict(status="verified", inventory_complete=True, observed=2, eligible=2,
                             missing=0, unsupported=0, digest="8"*64,
                             identity=dict(tree_sha=pins.tree_sha, commit_sha=self.hold.commit_sha,
                                           run_id="run", repository=self.hold.repository))
        rows = {key: dict(id=key, presented_score=0) for key in proof.inputs._CONTROLS}
        self.assessment = dict(sections=list(rows.values()))
        self.rows = rows
        record = dict(version=POLICY, assurance="first_party", evidence_ledger_id="ledger",
                      qualification_sha256=pins.qualification_sha256, deployed_tree_sha=pins.deployment_tree,
                      deployed_commit_sha=pins.deployment_commit, request_sha256=self.hold.request_sha256, score=0)
        rows["architecture_debt"]["score_input_provenance"] = dict(
            version=POLICY, accepted_score=0, declared_measurement=record)
        rows["velocity_complexity"]["score_input_provenance"] = dict(
            architecture_policy=POLICY, receipt_sha256=self.workflow["digest"], ci_score=0, architecture_score=0)

    def test_zero_requires_verified_workflow(self):
        self.assertEqual(proof._scores(self.assessment, self.workflow, self.hold)["velocity_complexity"], 0)
        for incoming in (dict(status="incomplete"), dict(observed=1), dict(inventory_complete=False),
                         dict(identity={**self.workflow["identity"], "tree_sha": "b"*40})):
            with self.assertRaisesRegex(ValueError, "workflow"):
                proof._scores(self.assessment, {**self.workflow, **incoming}, self.hold)
        self.rows["ci_cd"]["presented_score"] = None
        with self.assertRaisesRegex(ValueError, "unsupported"):
            proof._scores(self.assessment, self.workflow, self.hold)

    def test_capacity_uses_the_same_seven_scores(self):
        self.rows["ci_cd"]["presented_score"] = 75
        capacity = self.rows["velocity_complexity"]
        capacity["score_input_provenance"]["ci_score"] = 75
        with self.assertRaisesRegex(ValueError, "calculation"):
            proof._scores(self.assessment, self.workflow, self.hold)
        capacity["presented_score"] = 30
        self.assertEqual(proof._scores(self.assessment, self.workflow, self.hold)["velocity_complexity"], 30)

    def test_distinguish_revocation_and_expiry(self):
        @dataclass
        class Run:
            run_id: str = "run"
            revision: int = 1

        cur = MagicMock()

        @contextmanager
        def transaction():
            yield cur

        store = SimpleNamespace(p="?", _transaction=transaction)
        for age, state, expected in ((25, "active", "expired"), (1, "revoked", "revoked"),
                                     (1, "active", None), (25, "revoked", None)):
            time = (datetime.now(UTC) - timedelta(hours=age)).isoformat().replace("+00:00", "Z")
            auth = dict(run_id="run", revision=1, physical_pair_verified_at_utc=time)
            cur.fetchone.return_value = (state, json.dumps(auth), "{}")
            for reason in ("expired", "revoked"):
                if expected == reason:
                    self.assertEqual(proof._withdrawal(store, Run(), {}, reason)[0], state)
                else:
                    with self.assertRaisesRegex(ValueError, "denial"):
                        proof._withdrawal(store, Run(), {}, reason)
