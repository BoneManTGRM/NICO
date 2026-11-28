from io import BytesIO
import unittest

from pypdf import PdfReader

from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY
from nico.v2_dark_branded_cover import _cover
from nico.v2_dark_branded_cover_readiness_v4 import _replace_cover_readiness_text


class OrdinaryCoverFontPortability(unittest.TestCase):
    def test_localized_cover_embeds_each_font_and_preserves_exact_draft_labels(self):
        canonical = {
            "identity": {"repository": "Example/Project", "commit_sha": "a" * 40},
            "assessment": {"technical_score": 97, "evidence_adjusted_score": 91},
        }
        for spanish in (False, True):
            with self.subTest(spanish=spanish):
                pdf = _replace_cover_readiness_text(_cover(canonical, spanish=spanish))
                page = PdfReader(BytesIO(pdf)).pages[0]
                fonts = [font.get_object() for font in page["/Resources"]["/Font"].values()]
                self.assertGreaterEqual(len(fonts), 2)
                for font in fonts:
                    self.assertIn("/FontFile2", font["/FontDescriptor"].get_object())
                text = " ".join(page.extract_text().split())
                required = (ES_BOUNDARY, "MADUREZ TÉCNICA", "Pendiente", "Bloqueada") if spanish else (
                    EN_BOUNDARY, "TECHNICAL MATURITY", "Pending", "Blocked")
                for label in (*required, "NICO COMPREHENSIVE", "97/100", "91/100", "a" * 40):
                    self.assertIn(label, text)
