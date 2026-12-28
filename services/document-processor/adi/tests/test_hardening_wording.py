"""Report wording and detailed-line quality: whole words, empty sides stated, party names withheld with opaque references, no shortage or loss claims."""
import copy
import unittest

from adi import demo
from adi import privacy as P
from adi.reports import ReportOptions, excel_report, pdf_report
from adi.tests.support import NoNetworkTestCase
from adi.tests.test_hardening_pdf import redigest


class SingleLineTests(unittest.TestCase):
    def test_a_long_value_ends_on_a_whole_word(self):
        out = P.single_line("Invoiced quantity versus shipped quantity", 36)
        self.assertEqual(out, "Invoiced quantity versus shipped…")
        self.assertTrue(len(out) <= 36)

    def test_a_value_without_spaces_is_cut_at_the_limit(self):
        out = P.single_line("X" * 100, 20)
        self.assertEqual(len(out), 20)
        self.assertTrue(out.endswith("…"))

    def test_a_short_value_is_unchanged_and_never_ends_with_dangling_punctuation(self):
        self.assertEqual(P.single_line("Harbor Components & Co.", 40), "Harbor Components & Co.")
        self.assertNotIn("&…", P.single_line("Harbor Components & Controls Limited", 22))

    def test_it_still_neutralises_placeholders_and_control_characters(self):
        self.assertNotIn("{{", P.single_line("{{total}} ‮ evil\n\nline"))


class PdfDetailedLineTests(NoNetworkTestCase):
    def report_with(self, a, b):
        r = copy.deepcopy(demo.pdf_fixture("mismatch"))
        f = next(x for x in r["deterministic"]["comparison"]["findings"] if x["outcome"] != "MATCH")
        f["sides"]["A"]["raw_value"], f["sides"]["B"]["raw_value"] = a, b
        return redigest(r)

    def line(self, report, **opts):
        text = pdf_report(report, ReportOptions(detail_level="detailed", **opts)).text
        return next(x for x in text.splitlines() if x.startswith("IP-") or x.startswith("XP-") or "): A " in x)

    def test_the_check_label_is_not_cut_in_the_middle_of_a_word(self):
        line = self.line(demo.pdf_fixture("mismatch"))
        self.assertIn("(Invoiced quantity versus shipped quantity)", line)

    def test_an_empty_side_is_stated_not_left_blank(self):
        line = self.line(self.report_with("", "9"))
        self.assertIn("A (none) | B 9", line)
        self.assertIn("A (لا يوجد)", self.line(self.report_with(None, "9"), language="ar"))

    def test_opaque_references_withhold_party_names_but_keep_numbers(self):
        r = self.report_with("Harbor Components & Co.", "9 pcs")
        plain = self.line(r)
        self.assertIn("Harbor Components", plain)
        opaque = self.line(r, opaque_refs=True)
        self.assertNotIn("Harbor", opaque)
        self.assertIn("A [text withheld] | B 9 pcs", opaque)

    def test_the_withheld_marker_in_arabic(self):
        self.assertIn("[نص محجوب]", self.line(self.report_with("Harbor Components", "9"), language="ar", opaque_refs=True))


class ExcelWordingTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.blobs = demo.excel_demo_result()

    def test_documentary_differences_are_not_called_shortages_or_losses_in_both_languages(self):
        en = excel_report(self.result, ReportOptions(language="en")).text
        ar = excel_report(self.result, ReportOptions(language="ar")).text
        self.assertIn("not confirmed shortages or losses", en)
        self.assertIn("وليست نقصًا مؤكدًا أو خسائر مؤكدة", ar)
        for word in ("shortage of", "missing stock", "lost", "owed", "claim", "refund", "penalty", "fraud", "theft"):
            self.assertNotIn(word, en.lower())


if __name__ == "__main__":
    unittest.main()
