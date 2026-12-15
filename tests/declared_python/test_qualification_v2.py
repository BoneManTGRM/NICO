"""Offline negative contracts. No custody provisioning, reserved case or run."""
from copy import deepcopy
from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import patch

from nico import declared_python_comparison_v2 as rows
from nico import declared_python_qualification_v2 as gate
from nico import declared_python_readers_v2 as readers


def example():
    return [dict(id=rule, outcome="pass", direct_lines=sites, dynamic_lines=[], uncertain_lines=[])
            for rule, sites in zip(rows.RULES, ([], [10], [8], [20]), strict=True)]


class QualificationContract(TestCase):
    def test_false_agreement_and_disagreement(self):
        good = example()
        for key, changed in (("direct_lines", [8]), ("uncertain_lines", [11]),
                             ("dynamic_lines", [13]), ("outcome", "unresolved")):
            bad = deepcopy(good)
            bad[1][key] = changed
            for primary, other in ((good, bad), (bad, good), (bad, bad)):
                with self.assertRaises(ValueError):
                    rows.match(good, primary, other)

    def test_canonical_coordinates(self):
        for sites in ([True], [1.0], [0], [-1], [3, 2], [3, 3], None):
            bad = example()
            bad[1]["direct_lines"] = sites
            with self.assertRaises(ValueError):
                rows.sites(bad)
        for bad in ([], example()[:-1], example()[::-1], example() * 2):
            with self.assertRaises(ValueError):
                rows.sites(bad)

    def test_untrusted_inputs(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b"[]", b"", b" " * 262145):
            with self.assertRaises(ValueError):
                rows.document(raw)
        with self.assertRaises(ValueError):
            rows.document(b'{}', gate.NATURAL)
        with self.assertRaises(ValueError):
            gate._replay(None, b'{}', None)
        self.assertIsNone(gate.current_qualification())
        self.assertIsNone(gate._CUSTODY)
        self.assertIsNone(gate._RETAINED)
        with self.assertRaises(ValueError):
            gate._event(None, gate.NATURAL.encode(), "natural_source_only")

    def test_no_premature_open(self):
        now = datetime.now(UTC)
        plan = dict(cases={"conforming": dict(source_sha256="a"*64, witness_blob="b"*40)},
                    reserved={}, frozen_at=rows.stamp(now))
        with patch.object(gate, "_replay", return_value=(plan, {}, {})), \
             patch.object(gate, "_opening", side_effect=AssertionError) as opening:
            with self.assertRaisesRegex(ValueError, "custodian unavailable"):
                gate.qualify(None, b"", "a"*64, gate.Evidence(b"", b"", b""))
            # Even if all events existed, simultaneous release is too early.
            with patch.object(gate, "_event", return_value=now):
                with self.assertRaisesRegex(ValueError, "premature"):
                    gate.qualify(None, b"", "a"*64, gate.Evidence(b"", b"", b""))
            opening.assert_not_called()

    def test_distinct_readers_and_runtime_are_material(self):
        pins = readers.readers()["reader_sha256"]
        self.assertNotEqual(pins["primary"], pins["countercheck"])
        original = gate.evaluator_digest()
        with patch.object(readers, "runtime", return_value={"python": "changed"}):
            self.assertNotEqual(original, gate.evaluator_digest())

    def test_distinct_source_and_canonical_members(self):
        case = {k: "a"*(64 if k.endswith("sha256") else 40) for k in rows.IDS}
        case.update(expected=example(), members={}, origin="natural")
        other = deepcopy(case)
        other["origin"] = rows.CONTROLLED
        other["expected"][0].update(outcome="violation", direct_lines=[3])
        cases = {"conforming": case, "forbidden": other}
        roles = tuple(cases)
        for field in rows.IDS:
            if field == "witness_blob":
                continue
            row = deepcopy(other)
            for key in rows.IDS:
                if key != field and key != "witness_blob":
                    row[key] = "b" * len(case[key])
            with self.assertRaisesRegex(ValueError, "duplicate " + field):
                rows.population(dict(cases, forbidden=row), roles)
        row = {k: v for k, v in case.items() if k != "expected"}
        row.update(primary=example(), countercheck=example(), complete=True)
        for mutation in (dict(complete=False), dict(members={"changed": {}}), dict(origin=rows.CONTROLLED)):
            with self.assertRaises(ValueError):
                rows.compare({"conforming": case}, {"conforming": dict(row, **mutation)}, ("conforming",))
