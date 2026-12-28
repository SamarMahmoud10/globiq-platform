"""The report layout is the same statements as the deterministic text: composing it in canonical order reproduces every existing report byte for byte."""
import unittest

from adi import demo
from adi.reports import ReportOptions, excel_report, pdf_report
from adi.reports.common import ReportError


class LayoutEquivalenceTests(unittest.TestCase):
    def test_canonical_composition_equals_the_deterministic_text(self):
        res, _ = demo.excel_demo_result()
        cases = [excel_report(res, ReportOptions(language=l, detail_level=d, max_findings=n)) for l in ("en", "ar") for d in ("summary", "detailed") for n in (0, 3, 5)]
        cases += [pdf_report(demo.pdf_fixture(name), ReportOptions(language=l, detail_level=d)) for name in demo.PDF_FIXTURES for l in ("en", "ar") for d in ("summary", "detailed")]
        for b in cases:
            self.assertEqual(b.layout.compose()[0], b.text)

    def test_segments_are_identified_and_can_be_reordered_without_changing_their_lines(self):
        b = excel_report(demo.excel_demo_result()[0], ReportOptions(detail_level="detailed", max_findings=3))
        ids = [s.id for s in b.layout.segments]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue({"items", "discrepancies", "amounts", "non_loss_notice", "open_items"} <= set(ids))
        swapped = [ids[1], ids[0]] + ids[2:]
        text, _ = b.layout.compose(segment_ids=swapped)
        self.assertEqual(sorted(text.splitlines()), sorted(b.text.splitlines()))
        self.assertNotEqual(text, b.text)

    def test_a_dropped_finding_is_counted_as_hidden_not_lost(self):
        b = excel_report(demo.excel_demo_result()[0], ReportOptions(detail_level="detailed", max_findings=3))
        keep = [f.source_id for f in b.layout.findings][:1]
        text, hidden = b.layout.compose(finding_ids=keep)
        self.assertEqual(hidden, b.layout.findings_hidden_base + 2)
        self.assertIn("+%d more" % hidden, text)

    def test_an_over_budget_mandatory_part_is_an_error(self):
        b = excel_report(demo.excel_demo_result()[0], ReportOptions(max_chars=1000))
        b.layout.max_chars = 150
        with self.assertRaises(ReportError):
            b.layout.compose()


if __name__ == "__main__":
    unittest.main()
