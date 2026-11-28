from io import BytesIO
import unittest

from nico.v2_dark_branded_cover import _cover, _fit_line
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth


class CoverTextFitTests(unittest.TestCase):
    def test_width_truncation_counts_glyphs_and_marks_omission(self):
        for value in ("W" * 82, "ÉW" * 44):
            trimmed = _fit_line(value, "Helvetica", 11, 320)
            self.assertTrue(trimmed.endswith("..."))
            self.assertLessEqual(stringWidth(trimmed, "Helvetica", 11), 320)
            self.assertTrue(value.startswith(trimmed[:-3]))
        self.assertEqual(
            _fit_line("Example/Report", "Helvetica", 11, 320), "Example/Report"
        )

    def test_bilingual_cover_contains_wide_text_and_aligns_distinct_scores(self):
        repo = "W" * 38 + "/" + "W" * 43
        priority = "ÉW" * 44
        canonical = {
            "identity": {"repository": repo, "commit_sha": "a" * 40},
            "assessment": {"technical_score": 97, "evidence_adjusted_score": 91},
            "canonical_findings": [{"decision_title": priority}],
        }
        for spanish in (False, True):
            with self.subTest(spanish=spanish):
                page = PdfReader(BytesIO(_cover(canonical, spanish=spanish))).pages[0]
                positions = {}

                def visit(value, _cm, tm, _font, _size):
                    if value.strip():
                        positions[value.strip()] = (tm[4], tm[5])

                page.extract_text(visitor_text=visit)
                repo_text = _fit_line(repo, "Helvetica-Bold", 11, 502)
                priority_text = _fit_line(priority, "Helvetica", 8, 481)
                self.assertIn(repo_text, positions)
                self.assertIn(priority_text, positions)
                self.assertIn("a" * 40, positions)
                technical = "MADUREZ TÉCNICA" if spanish else "TECHNICAL MATURITY"
                adjusted = "AJUSTE POR EVIDENCIA" if spanish else "EVIDENCE-ADJUSTED"
                self.assertEqual(positions[technical][0], positions["97/100"][0])
                self.assertEqual(positions[adjusted][0], positions["91/100"][0])
        self.assertEqual(canonical["identity"]["repository"], repo)
