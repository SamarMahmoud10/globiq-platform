"""PDF report review: real Local Document Agent reports for the paths the first fixture did not cover (clean match, refused document, unsupported pair)."""
import copy
import unittest

from adi import demo
from adi.privacy import CHANNEL_NOTIFICATION, validate_outbound
from adi.reports import ReportOptions, ReportRefused, pdf_report, verify_pdf_report
from adi.reports.common import STATUS_OPEN, STATUS_PASS
from adi.tests.support import NoNetworkTestCase


def failed(v):
    return sorted(c.id for c in v.checks if not c.ok)


class RealReportPathsTests(NoNetworkTestCase):
    def test_every_bundled_report_verifies_and_passes_the_outbound_gate_in_both_languages_and_levels(self):
        for name in demo.PDF_FIXTURES:
            report = demo.pdf_fixture(name)
            for lang in ("en", "ar"):
                for level in ("summary", "detailed"):
                    b = pdf_report(report, ReportOptions(language=lang, detail_level=level))
                    self.assertNotEqual(b.verification.status, "FAIL", (name, lang, level))
                    validate_outbound(b.text, CHANNEL_NOTIFICATION)
                    self.assertLessEqual(len(b.text), 1000)

    def test_a_clean_match_states_it_only_within_the_checked_scope_and_needs_no_review(self):
        b = pdf_report(demo.pdf_fixture("matched"), ReportOptions())
        self.assertEqual(b.verification.status, STATUS_PASS)
        self.assertIn("matched within the checked scope", b.text)
        self.assertIn("Human review needed: no", b.text)
        self.assertIn("*Open items*: none", b.text)
        self.assertIn("Not an approval", b.text)

    def test_a_refused_document_produces_a_clear_no_comparison_report(self):
        report = demo.pdf_fixture("refused_document")
        b = pdf_report(report, ReportOptions())
        self.assertEqual(b.verification.status, STATUS_OPEN)
        self.assertIn("No comparison was produced", b.text)
        self.assertIn("DOCUMENT_NOT_PROCESSED", b.text)
        for forbidden in ("*Result*", "*Checks*", "Human review needed", "match "):
            self.assertNotIn(forbidden, b.text)
        self.assertFalse(b.facts["compared"])
        self.assertEqual(b.facts["refusal_codes"], ["DOCUMENT_NOT_PROCESSED"])

    def test_an_unsupported_pair_produces_a_clear_no_comparison_report(self):
        b = pdf_report(demo.pdf_fixture("unsupported_pair"), ReportOptions(language="ar"))
        self.assertIn("PAIR_NOT_CONFIGURED", b.text)
        self.assertIn("*لم تتم المقارنة*", b.text)

    def test_a_refused_run_cannot_be_dressed_up_as_compared(self):
        r = copy.deepcopy(demo.pdf_fixture("refused_document"))
        r["run"]["comparison_state"]["state"] = "compared"
        with self.assertRaises(ReportRefused):
            pdf_report(r)
        self.assertTrue(failed(verify_pdf_report(r)))


if __name__ == "__main__":
    unittest.main()
