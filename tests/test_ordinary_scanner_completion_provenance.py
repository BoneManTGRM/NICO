from copy import deepcopy
import unittest
from nico.scanner_applicability_v1 import scanner_execution_summary
from nico.comprehensive_spanish_canonical_report_v87 import _translate_presentation


class Summary(unittest.TestCase):
    def setUp(self):
        sha = 'a' * 40
        self.fresh = [dict(scanner_name=x, applicable=True, completed=True,
                           execution_observed_for_this_report=True, current_run=True)
                      for x in ('bandit', 'eslint', 'gitleaks', 'npm-audit', 'osv-scanner',
                                'pip-audit', 'semgrep', 'trufflehog')]
        self.ts = dict(scanner_name="typescript", applicable=True, completed=True,
                       commit_sha=sha, ci_source_sha=sha, verified_for_this_report=True,
                       metadata_authenticated=True, execution_observed_for_this_report=False,
                       raw_artifact_retention_complete=True, output_capture_complete=True,
                       current_run=False, execution_source="authenticated_nico_postbuild_ci")

    def test_distinguishes_8_fresh_and_1_retained_ci_in_both_languages(self):
        rows = self.fresh + [self.ts]
        before = deepcopy(rows)
        en = scanner_execution_summary(rows)
        es = scanner_execution_summary(rows, spanish=True)
        self.assertIn('9 of 9 required analyzers have completed execution evidence.', en)
        self.assertIn('8 from this assessment; 1 from retained authenticated CI; 0 unspecified.', en)
        self.assertIn('8 de esta evaluación; 1 de CI autenticada anterior; 0 de origen no especificado.', es)
        self.assertEqual(_translate_presentation(en), es)
        self.assertEqual(rows, before)

    def test_unknown_is_not_fresh(self):
        self.fresh[0].pop('execution_observed_for_this_report')
        en = scanner_execution_summary(self.fresh + [self.ts])
        self.assertIn('7 from this assessment; 1 from retained authenticated CI; 1 unspecified.', en)

    def test_mismatched_retained_source_does_not_get_provenance_label(self):
        self.ts['ci_source_sha'] = 'b' * 40
        self.assertNotIn('from retained authenticated CI', scanner_execution_summary(self.fresh + [self.ts]))

    def test_unknown_applicability_and_exclusion_keep_their_counts(self):
        records = [{"completed": False}, {"completed": True, "applicable": False}]
        text = scanner_execution_summary(records)
        self.assertIn("0 of 1", text)
        self.assertIn("unproven: 1; not applicable: 1", text)

    def test_legacy_and_fresh_only_wording_unchanged(self):
        self.assertTrue(scanner_execution_summary(self.fresh).startswith("8 of 8 required scanner executions completed."))
        self.assertTrue(scanner_execution_summary(self.fresh, spanish=True).startswith(
            "Se completaron 8 de 8 ejecuciones requeridas de analizadores."))
