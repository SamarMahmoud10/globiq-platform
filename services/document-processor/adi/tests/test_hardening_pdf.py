"""PDF report review: real Local Document Agent reports for the paths the first fixture did not cover (clean match, refused document, unsupported pair)."""
import copy
import hashlib
import json
import unittest

from adi import demo
from adi.privacy import CHANNEL_NOTIFICATION, validate_outbound
from adi.reports import ReportOptions, ReportRefused, pdf_report, verify_pdf_report
from adi.reports.common import STATUS_OPEN, STATUS_PASS
from adi.reports.pdf import synthetic_attested
from adi.tests.support import NoNetworkTestCase


def failed(v):
    return sorted(c.id for c in v.checks if not c.ok)


def redigest(report):
    """What a buggy or hostile producer could do: change the result and recompute the content digest."""
    canonical = json.dumps(report["deterministic"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    report["content_digest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return report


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


class AssessmentConsistencyTests(NoNetworkTestCase):
    def test_the_bundled_reports_have_consistent_assessments(self):
        for name in ("mismatch", "matched"):
            self.assertNotIn("ASSESSMENT_CONSISTENT", failed(verify_pdf_report(demo.pdf_fixture(name))), name)

    def test_a_matched_category_over_a_potential_mismatch_finding_is_refused_even_with_a_valid_digest(self):
        r = copy.deepcopy(demo.pdf_fixture("mismatch"))
        r["deterministic"]["comparison"]["overall_assessment"]["result_category"] = "matched_within_checked_scope"
        redigest(r)
        self.assertEqual(failed(verify_pdf_report(r)), ["ASSESSMENT_CONSISTENT"])
        with self.assertRaises(ReportRefused):
            pdf_report(r)

    def test_a_missing_human_review_flag_is_refused(self):
        r = copy.deepcopy(demo.pdf_fixture("mismatch"))
        r["deterministic"]["comparison"]["overall_assessment"]["human_review_needed"] = False
        redigest(r)
        self.assertIn("ASSESSMENT_CONSISTENT", failed(verify_pdf_report(r)))

    def test_an_unknown_category_is_refused(self):
        r = copy.deepcopy(demo.pdf_fixture("matched"))
        r["deterministic"]["comparison"]["overall_assessment"]["result_category"] = "approved"
        redigest(r)
        self.assertIn("ASSESSMENT_CONSISTENT", failed(verify_pdf_report(r)))


class DataClassLabelTests(NoNetworkTestCase):
    def test_the_bundled_synthetic_reports_are_attested(self):
        for name in demo.PDF_FIXTURES:
            self.assertTrue(synthetic_attested(demo.pdf_fixture(name)), name)

    def test_a_report_without_the_agents_synthetic_attestation_cannot_be_labelled_synthetic(self):
        r = copy.deepcopy(demo.pdf_fixture("matched"))
        r["run"]["request"]["synthetic_attestation"] = False
        with self.assertRaises(ReportRefused) as e:
            pdf_report(r, ReportOptions(data_class="synthetic"))
        self.assertEqual(failed(e.exception.verification), ["DATA_CLASS_MATCHES_ATTESTATION"])
        b = pdf_report(r, ReportOptions(data_class="authorized_real"))          # the operator may still authorise it explicitly
        self.assertIn("authorized by the operator", b.text)
        self.assertNotIn("synthetic test data", b.text)

    def test_malformed_attestation_blocks_the_synthetic_label(self):
        for bad in (None, "yes", 1, {}):
            r = copy.deepcopy(demo.pdf_fixture("matched"))
            r["run"]["request"] = bad
            self.assertFalse(synthetic_attested(r))


if __name__ == "__main__":
    unittest.main()
