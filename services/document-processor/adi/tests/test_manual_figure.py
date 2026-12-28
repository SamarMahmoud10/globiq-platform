"""A hand-reported figure is compared locally and exactly; a difference is reported as unresolved and never changes the system figure."""
import unittest
from decimal import Decimal

from adi import demo
from adi.reports import ManualFigure, ReportOptions, ReportRefused, excel_report

RESULT = demo.excel_demo_result()[0]


class ManualFigureTests(unittest.TestCase):
    def test_a_one_unit_difference_stays_unresolved_and_the_system_figure_is_not_changed(self):
        b = excel_report(RESULT, ReportOptions(), manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        self.assertIn("+52.000 (2)", b.text)                           # the system's positive total, untouched
        self.assertIn("53.000 KWD vs system 52.000 KWD; difference +1.000 KWD UNRESOLVED", b.text)
        self.assertIn("*Open for review*: 1", b.text)
        self.assertEqual(b.verification.status, "PASS_WITH_OPEN_ITEMS")
        self.assertEqual([u["code"] for u in b.verification.unresolved], ["MANUAL_FIGURE_DIFFERENCE"])
        self.assertNotIn("53.000 (", b.text)                           # the manual figure is never presented as a system total

    def test_an_equal_figure_is_reported_as_agreeing_with_no_open_item(self):
        b = excel_report(RESULT, ReportOptions(), manual=ManualFigure("XR-AMT-PO", Decimal("52.0")))
        self.assertIn("agrees with the system figure", b.text)
        self.assertIn("*Open for review*: none", b.text)

    def test_arithmetic_is_exact_to_three_decimals(self):
        b = excel_report(RESULT, ReportOptions(), manual=ManualFigure("XR-AMT-PO", Decimal("52.001")))
        self.assertIn("difference +0.001 KWD UNRESOLVED", b.text)

    def test_a_figure_for_a_field_that_was_not_compared_is_refused(self):
        with self.assertRaises(ReportRefused) as ctx:
            excel_report(RESULT, ReportOptions(), manual=ManualFigure("XR-AMT-RECEIVED", Decimal("1")))
        self.assertIn("MANUAL_FIGURE_COMPARABLE", ctx.exception.verification.checks[-1].id)

    def test_arabic_report_states_it_too(self):
        b = excel_report(RESULT, ReportOptions(language="ar"), manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        self.assertIn("غير محسوم", b.text)

    def test_without_a_manual_figure_the_report_is_unchanged(self):
        self.assertEqual(excel_report(RESULT, ReportOptions()).text, excel_report(RESULT, ReportOptions(), manual=None).text)
        self.assertNotIn("Manual figure", excel_report(RESULT, ReportOptions()).text)


if __name__ == "__main__":
    unittest.main()
