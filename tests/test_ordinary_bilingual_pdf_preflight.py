import unittest

from scripts.ordinary_bilingual_pdf_preflight import check_report, cover_font_warning

COMMIT = "a" * 40
RUN = "comprun_" + "b" * 32
EN = "TECHNICAL MATURITY   EVIDENCE-ADJUSTED   HUMAN REVIEW"
ES = "MADUREZ TÉCNICA   AJUSTE POR EVIDENCIA   REVISIÓN HUMANA"
BODY = ("The scope is pinned to the reported commit.\n"
        "The exact source snapshot was retained independently.\n"
        "The evidence table lists every measured section.\n"
        "Any unavailable measurements remain explicitly marked.\n")


def fixture(label=EN, score="97/100  91/100", commit=COMMIT, identity=RUN):
    return f"{label}\n\n{score}   Pending\n{commit}\fIdentity: {identity}\n{BODY}\f"


class OrdinaryBilingualPDFPreflight(unittest.TestCase):
    def check(self, text, locale="en"):
        return check_report(text, locale=locale, commit=COMMIT, run_id=RUN, scores=(97, 91))

    def test_both_locale_covers_check_the_ordered_score_pair(self):
        self.assertEqual(self.check(fixture()), [])
        self.assertEqual(self.check(fixture(ES), "es-MX"), [])
        self.assertEqual(self.check(fixture(ES)), ["cover_labels_missing_or_wrong_language"])
        self.assertEqual(self.check(fixture(score="91/100  97/100")), ["cover_scores_differ_from_evidence"])

    def test_reject_wrong_snapshot_or_run_even_if_expected_run_is_in_an_appendix(self):
        text = fixture(commit="c" * 40, identity="comprun_" + "d" * 32)
        text += "Appendix\fAppendix 2\fAppendix 3\f" + RUN
        self.assertEqual(self.check(text), ["cover_commit_does_not_match", "front_matter_run_does_not_match"])

    def test_duplicate_substantial_text_ignores_only_last_page_number(self):
        text = fixture() + BODY + "Document page 3 of 4\f" + BODY + "Document page 4 of 4\f"
        self.assertEqual(self.check(text), ["duplicate_page_text_3_4"])

    def test_blank_body_is_not_a_pass(self):
        self.assertEqual(self.check(fixture() + "Página del documento 3 de 3\f"),
                         ["page_3_no_extractable_body"])

    def test_font_inventory_distinguishes_embedded_advisory_and_unmeasured(self):
        self.assertIsNone(cover_font_warning("Bitstream Vera  TrueType  WinAnsi  yes yes yes 8 0"))
        self.assertIn("substitution", cover_font_warning("Helvetica Type 1 WinAnsi no no no 8 0"))
        self.assertIn("not measured", cover_font_warning("Header only"))
