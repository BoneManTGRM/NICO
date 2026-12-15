"""Offline contracts. No trust material, release activation, or issued reports."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from nico import declared_python_policy_v1 as shared
from nico import declared_python_policy_v2 as release
from nico import declared_python_report_v1 as display
from nico import ordinary_first_party_policy_v1 as reports
from nico import ordinary_score_inputs as inputs


class ReportAdapter(TestCase):
    def test_disabled(self):
        self.assertEqual(shared._release(release.VERSION), (None, None))
        proposed = dict(version=release.VERSION, policy=release.VERSION, qualified=True, adopted=True,
                        decision_sha256="a" * 64, request_sha256="sha256:" + "a" * 64)
        self.assertIsNone(release.verify_hold(proposed))
        self.assertIsNone(shared.scoring_input(proposed, proposed, None))
        self.assertFalse(shared.workflow_matches(proposed, release.VERSION))
        self.assertEqual(inputs.architecture_input(proposed, proposed)[1]["version"], inputs.ARCHITECTURE)
        self.assertFalse(release.valid_request("sha256:" + "0" * 64))
        self.assertFalse(release.valid_request("a" * 64))
        self.assertTrue(release.valid_request(proposed["request_sha256"]))

    def test_unavailable(self):
        proof = shared._proof(None, None, release.VERSION)
        self.assertTrue(shared.valid_record(proof, {}))
        self.assertFalse(shared.current_input({}, {}, None, proof))
        section = {"score_input_provenance": proof}
        capacity = inputs.delivery_input({}, {}, section, {})
        self.assertEqual(capacity["architecture_policy"], release.VERSION)
        self.assertIsNone(capacity["accepted_score"])
        with self.assertRaises(ValueError):
            shared._proof(None, dict(version=shared.VERSION, score=100), release.VERSION)
        self.assertFalse(shared.valid_record(dict(proof, declared_measurement={"version": shared.VERSION}), {}))

    def test_bilingual_retained_disclosure(self):
        source, rules = display._scope()
        findings = [dict(rule=r["rule"], outcome="unresolved", reason="missing", lines=[]) for r in rules]
        record = dict(source=source, rules=findings, score=None, digest="1" * 64)
        legacy = display.projection(dict(record, version=shared.VERSION))
        table = display.projection(dict(record, version=release.VERSION))
        self.assertEqual(display.retained_projection(table), table)
        self.assertEqual(display.retained_projection(legacy), legacy)
        rows = table["rows"]
        self.assertIn("controlled first-party", rows[2][1])
        self.assertIn("casos propios controlados", reports.COPY_ES[rows[2][1]])
        swapped = deepcopy(table)
        swapped["rows"][2] = legacy["rows"][2]
        with self.assertRaises(ValueError):
            display.retained_projection(swapped)
        for locale, copy in (("en", {}), ("es-MX", reports.COPY_ES)):
            cells = [table["title"], *(cell for row in rows for cell in row)]
            text = "\n".join(str(copy.get(cell, cell)) for cell in cells)
            reader = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: text)])
            reports.verify_retained(reader, rows, locale)
            text += "\n" + shared.VERSION
            with self.assertRaises(ValueError):
                reports.verify_retained(reader, rows, locale)
