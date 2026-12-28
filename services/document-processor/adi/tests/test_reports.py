import copy
import json
import unittest
from decimal import Decimal

from adi import demo
from adi import privacy as P
from adi.reports import ReportOptions, ReportRefused, excel_report, pdf_report, verify_excel_result, verify_pdf_report
from adi.reports.common import fmt_amount, fmt_quantity, STATUS_FAIL, STATUS_OPEN, STATUS_PASS
from adi.reports import excel as EX
from adi.tests.support import NoNetworkTestCase
from excel_reconciliation.pipeline import run_reconciliation
from excel_reconciliation.reconcile import canonical_digest
from excel_reconciliation.tests import helpers as H


def failed(v):
    return sorted(c.id for c in v.checks if not c.ok)


def redigest(r):
    r.pop("content_digest", None)
    r["content_digest"] = canonical_digest(r)
    return r


class ExcelReportTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.blobs = demo.excel_demo_result()

    def fresh(self):
        return copy.deepcopy(self.result)

    # ---- correct values, taken from the structured result
    def test_reference_shaped_values_come_from_the_engine(self):
        b = excel_report(self.result, ReportOptions(), self.blobs)
        self.assertEqual(b.verification.status, STATUS_PASS)
        for expected in ("97 fully matched", "- Quantity: 2", "- Monetary: 2", "KWD", "+52.000 (2)", "gross 52.000"):
            self.assertIn(expected, b.text)
        h = self.result["summary"]["headline"]
        self.assertEqual((h["quantity_discrepancies"], h["monetary_discrepancies"], self.result["summary"]["items"]["fully_matched_items"]), (2, 2, 97))

    def test_amounts_keep_exact_decimals_and_currency_precision(self):
        self.assertEqual(fmt_amount(Decimal("52"), "KWD"), "52.000")
        self.assertEqual(fmt_amount("3384.6", "USD", signed=True), "+3384.60")
        self.assertEqual(fmt_amount("0.1234", "KWD"), "0.1234")                      # never rounded
        self.assertEqual(fmt_amount("1200", "JPY"), "1200")
        self.assertEqual(fmt_quantity("12.500"), "12.5")
        self.assertEqual(Decimal("30.250") + Decimal("21.750"), Decimal("52.000"))

    def test_the_numbers_change_when_the_data_changes_nothing_is_hardcoded(self):
        old = demo.AMOUNT_DIFF.copy()
        try:
            demo.AMOUNT_DIFF.update({5: Decimal("10.125"), 6: Decimal("0.500")})
            r, blobs = demo.excel_demo_result()
        finally:
            demo.AMOUNT_DIFF.clear()
            demo.AMOUNT_DIFF.update(old)
        text = excel_report(r, ReportOptions(), blobs).text
        self.assertIn("+10.625 (2)", text)
        self.assertNotIn("52.000", text)

    def test_discrepancies_are_not_called_losses(self):
        text = excel_report(self.result).text
        self.assertIn("not confirmed shortages or losses", text)
        self.assertIn("Not an approval", text)
        for word in ("lost", "owed", "claim", "refund", "penalty", "fraud"):
            self.assertNotIn(word, text.lower())

    # ---- every verification gate
    def assertRefused(self, mutate, expected_check, rebuild_digest=True):
        r = self.fresh()
        mutate(r)
        if rebuild_digest:
            redigest(r)
        with self.assertRaises(ReportRefused) as ctx:
            excel_report(r, ReportOptions(), self.blobs)
        self.assertIn(expected_check, failed(ctx.exception.verification))

    def test_tampered_digest_is_refused(self):
        self.assertRefused(lambda r: r["summary"]["headline"].update(total_discrepancies=5), "CONTENT_DIGEST", rebuild_digest=False)

    def test_wrong_headline_count_is_refused(self):
        self.assertRefused(lambda r: r["summary"]["headline"].update(quantity_discrepancies=3), "COUNTS_MATCH_FINDINGS")

    def test_wrong_matched_count_is_refused(self):
        self.assertRefused(lambda r: r["summary"]["items"].update(fully_matched_items=98), "MATCHED_RECORDS")

    def test_wrong_difference_arithmetic_is_refused(self):
        def mutate(r):
            f = next(x for x in r["findings"] if x["rule_id"] == "XR-AMT-PO")
            f["difference"]["value"] = "30.260"
        self.assertRefused(mutate, "DIFFERENCE_ARITHMETIC")

    def test_wrong_financial_total_is_refused(self):
        self.assertRefused(lambda r: r["financial_summary"]["fields"][0].update(positive_total="53"), "FINANCIAL_TOTALS")

    def test_currency_inconsistency_is_refused(self):
        self.assertRefused(lambda r: r["financial_summary"].update(currency="USD"), "CURRENCY_CONSISTENT")

    def test_a_finding_in_another_currency_is_refused(self):
        def mutate(r):
            next(x for x in r["findings"] if x["rule_id"] == "XR-AMT-PO")["measure"]["currency"] = "USD"
        self.assertRefused(mutate, "CURRENCY_ON_FINDINGS")

    def test_failed_evidence_self_check_is_refused(self):
        self.assertRefused(lambda r: r["evidence_self_check"].update(verified=r["evidence_self_check"]["checked"] - 1), "EVIDENCE_SELF_CHECK")

    def test_missing_evidence_cells_are_refused(self):
        def mutate(r):
            next(x for x in r["findings"] if x["status"] == "MISMATCH")["evidence"]["primary"] = []
        self.assertRefused(mutate, "EVIDENCE_PRESENT")

    def test_evidence_is_rechecked_against_the_workbook_bytes(self):
        ok = verify_excel_result(self.result, self.blobs)
        self.assertIn("EVIDENCE_RECHECK_FROM_FILES", [c.id for c in ok.checks])
        self.assertEqual(failed(ok), [])
        other = demo.excel_reference_shaped_workbooks()[0]
        swapped = {"a": other["b"], "b": other["b"]}
        self.assertIn("EVIDENCE_RECHECK_FROM_FILES", failed(verify_excel_result(self.result, swapped)))

    def test_incomplete_result_is_refused(self):
        r = self.fresh()
        del r["findings"]
        self.assertIn("COMPLETENESS_KEYS", failed(verify_excel_result(r)))
        r = self.fresh()
        del r["findings"][0]["values"]
        self.assertIn("COMPLETENESS_FINDINGS", failed(verify_excel_result(redigest(r))))

    def test_wrong_schema_or_llm_flag_is_refused(self):
        self.assertRefused(lambda r: r.update(schema="something-else/9"), "SCHEMA")
        self.assertRefused(lambda r: r["engine"].update(llm_used=True), "NO_LLM")

    def test_no_report_is_produced_when_verification_fails(self):
        r = self.fresh()
        r["summary"]["headline"]["total_discrepancies"] = 0
        with self.assertRaises(ReportRefused):
            excel_report(redigest(r))

    # ---- missing / unresolved findings and withheld currency
    def test_unresolved_findings_are_listed_in_the_report(self):
        r = H.golden_result()
        b = excel_report(r, ReportOptions())
        self.assertEqual(b.verification.status, STATUS_OPEN)
        n = len(b.verification.unresolved)
        self.assertGreater(n, 0)
        self.assertIn("*Open for review*: %d" % n, b.text)
        self.assertIn("only in A", b.text)                                   # missing items are reported, not hidden
        codes = {u["code"] for u in b.verification.unresolved}
        self.assertTrue(codes <= {"AMBIGUOUS", "NOT_COMPARABLE", "REQUIRES_REVIEW", "DATA_QUALITY"}, codes)

    def test_withheld_currency_produces_no_amounts_and_says_why(self):
        mapping = H.mapping_with({"currency": None}, {"currency": None})
        r, _ = run_reconciliation(H.blobs(), H.names(), mapping)
        b = excel_report(r)
        self.assertNotIn("Recorded amount differences", b.text)
        self.assertIn("Amounts withheld", b.text)
        self.assertEqual(failed(b.verification), [])
        self.assertTrue(any(u["code"].startswith("CURRENCY_") for u in b.verification.unresolved))

    def test_two_different_currencies_withhold_totals(self):
        mapping = H.mapping_with({"currency": "KWD"}, {"currency": "USD"})
        r, _ = run_reconciliation(H.blobs(), H.names(), mapping)
        text = excel_report(r).text
        self.assertIn("different currencies", text)

    # ---- the real golden synthetic run, unmodified by this package
    def test_the_existing_engine_result_verifies_without_modification(self):
        r = H.golden_result()
        self.assertEqual(failed(verify_excel_result(r, H.blobs())), [])
        self.assertEqual(r["content_digest"], canonical_digest({k: v for k, v in r.items() if k != "content_digest"}))

    # ---- presentation
    def test_arabic_report_uses_the_same_verified_numbers(self):
        en, ar = excel_report(self.result, ReportOptions(language="en")), excel_report(self.result, ReportOptions(language="ar"))
        for token in ("97", "52.000", "KWD", self.result["content_digest"][:12]):
            self.assertIn(token, ar.text)
        self.assertIn("خسائر", ar.text)
        self.assertEqual(P.violations(ar.text, "notification"), [])
        self.assertNotEqual(en.text, ar.text)

    def test_summary_level_names_no_item_file_or_company(self):
        text = excel_report(self.result, ReportOptions(detail_level="summary")).text
        for private in ("REG-0", "SYNTHETIC-REG", "Synthetic item", "Synthetic test company", ".xlsx", "XF-"):
            self.assertNotIn(private, text)

    def test_detailed_level_adds_findings_but_never_descriptions_or_cells(self):
        text = excel_report(self.result, ReportOptions(detail_level="detailed")).text
        self.assertIn("XF-0003 Amount REG-0005: A 18.750 | B 49.000 | +30.250", text)
        for private in ("Synthetic item", "Data!", "SYNTHETIC-REG", ".xlsx"):
            self.assertNotIn(private, text)

    def test_opaque_references_replace_item_codes_and_stay_local(self):
        b = excel_report(self.result, ReportOptions(detail_level="detailed", opaque_refs=True))
        self.assertIn("ITEM-001", b.text)
        self.assertNotIn("REG-0005", b.text)
        self.assertEqual(b.local_refs.resolve("ITEM-001") in {"REG-0003", "REG-0004", "REG-0005", "REG-0006"}, True)

    def test_report_fits_the_budget_and_drops_whole_lines_only(self):
        r = H.golden_result()
        mandatory = len(excel_report(r, ReportOptions(detail_level="summary")).text)
        tight = mandatory + 150
        for budget in (1000, tight):
            b = excel_report(r, ReportOptions(detail_level="detailed", max_chars=budget, max_findings=10))
            self.assertLessEqual(len(b.text), budget)
            for line in b.text.splitlines():
                self.assertFalse(line.endswith(("{{", "{")), line)
        b = excel_report(r, ReportOptions(detail_level="detailed", max_chars=tight, max_findings=10))
        self.assertRegex(b.text, r"\+\d+ more in the full report")
        self.assertIn("Verification:", b.text)                                    # the verification and reference lines always survive

    def test_a_budget_too_small_for_the_mandatory_lines_is_an_error_not_a_truncation(self):
        with self.assertRaises(Exception):
            excel_report(self.result, ReportOptions(max_chars=200))

    def test_every_rendered_report_passes_the_outbound_privacy_gate(self):
        for lang in ("en", "ar"):
            for detail in ("summary", "detailed"):
                for res in (self.result, H.golden_result()):
                    self.assertEqual(P.violations(excel_report(res, ReportOptions(language=lang, detail_level=detail)).text, "notification"), [])

    def test_hostile_cell_text_cannot_inject_placeholders_or_control_characters(self):
        r = self.fresh()
        for f in r["findings"]:
            if f["rule_id"] == "XR-AMT-PO":
                f["item"]["key"] = "{{total}}‮X\nY"
                break
        text = excel_report(redigest(r), ReportOptions(detail_level="detailed")).text
        self.assertNotIn("{{", text)
        self.assertNotIn("‮", text)

    def test_report_is_deterministic(self):
        a, b = excel_report(self.result, ReportOptions()), excel_report(copy.deepcopy(self.result), ReportOptions())
        self.assertEqual(a.content_sha256, b.content_sha256)


class PdfReportTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = demo.pdf_demo_report()

    def fresh(self):
        return copy.deepcopy(self.report)

    def redigest(self, r):
        r["content_digest"] = P.digest_of_text(json.dumps(r["deterministic"], sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        return r

    def test_values_come_from_the_comparison_result(self):
        b = pdf_report(self.report)
        c = self.report["deterministic"]["comparison"]["overall_assessment"]["outcome_counts"]
        self.assertIn("*Checks*: %d | match %d | mismatch %d" % (sum(c.values()), c["MATCH"], c["MISMATCH"]), b.text)
        self.assertIn("potential mismatch", b.text)
        self.assertIn("QUANTITY_DIFFERS", b.text)
        self.assertIn("declared by the tester, not verified", b.text)
        self.assertIn("Not an approval", b.text)
        self.assertEqual(b.verification.status, STATUS_OPEN)             # the mismatch is an open item for a human

    def test_summary_names_no_item_code_or_file(self):
        text = pdf_report(self.report).text
        for private in ("BK-R201", "inv_base", ".pdf", "Northgate", "SO70001"):
            self.assertNotIn(private, text)

    def test_detailed_shows_compared_values_only_for_non_matches(self):
        text = pdf_report(self.report, ReportOptions(detail_level="detailed")).text
        self.assertIn("IP-12 BK-R201", text)
        self.assertIn("A 10 | B 9", text)
        self.assertNotIn("Helmet", text)
        self.assertEqual(P.violations(text, "notification"), [])

    def test_arabic(self):
        text = pdf_report(self.report, ReportOptions(language="ar")).text
        self.assertIn("عدم تطابق محتمل", text)
        self.assertEqual(P.violations(text, "notification"), [])

    def test_tampering_is_refused(self):
        cases = {"CONTENT_DIGEST": lambda r: r["deterministic"]["comparison"]["findings"][0].update(outcome="MISMATCH"),
                 "OUTCOME_COUNTS": lambda r: r["deterministic"]["comparison"]["overall_assessment"]["outcome_counts"].update(MATCH=99),
                 "SCHEMA": lambda r: r.update(report_schema="x/1"),
                 "AUTHORITY_NON_AUTHORITATIVE": lambda r: r["authority"].update(granted_authority="FULL")}
        for check, mutate in cases.items():
            r = self.fresh()
            mutate(r)
            if check not in ("CONTENT_DIGEST", "SCHEMA", "AUTHORITY_NON_AUTHORITATIVE"):
                self.redigest(r)
            with self.assertRaises(ReportRefused) as ctx:
                pdf_report(r)
            self.assertIn(check, failed(ctx.exception.verification), check)

    def test_mismatch_with_equal_values_is_a_contradiction(self):
        r = self.fresh()
        f = next(x for x in r["deterministic"]["comparison"]["findings"] if x["outcome"] == "MISMATCH")
        f["normalized"]["B"] = f["normalized"]["A"]
        with self.assertRaises(ReportRefused) as ctx:
            pdf_report(self.redigest(r))
        self.assertIn("OUTCOME_CONSISTENT_WITH_VALUES", failed(ctx.exception.verification))

    def test_missing_evidence_is_refused(self):
        r = self.fresh()
        f = next(x for x in r["deterministic"]["comparison"]["findings"] if x["outcome"] == "MATCH")
        f["sides"]["A"]["evidence_id"] = None
        with self.assertRaises(ReportRefused) as ctx:
            pdf_report(self.redigest(r))
        self.assertIn("EVIDENCE_REFERENCES", failed(ctx.exception.verification))

    def test_unprocessed_document_is_refused(self):
        r = self.fresh()
        r["deterministic"]["documents"]["first"]["processing_outcome"] = "failed"
        with self.assertRaises(ReportRefused) as ctx:
            pdf_report(self.redigest(r))
        self.assertIn("DOCUMENTS_PROCESSED", failed(ctx.exception.verification))

    def test_a_refused_comparison_is_reported_as_not_performed(self):
        r = self.fresh()
        r["deterministic"]["comparison"] = None
        r["run"]["comparison_state"].update(state="not_run", refusal_codes=["PAIR_NOT_ELIGIBLE"])
        b = pdf_report(self.redigest(r))
        self.assertIn("No comparison was produced", b.text)
        self.assertIn("PAIR_NOT_ELIGIBLE", b.text)
        self.assertNotIn("*Result*", b.text)

    def test_report_is_deterministic_and_within_budget(self):
        a, b = pdf_report(self.report, ReportOptions(detail_level="detailed")), pdf_report(self.fresh(), ReportOptions(detail_level="detailed"))
        self.assertEqual(a.content_sha256, b.content_sha256)
        self.assertLessEqual(len(a.text), 1000)


if __name__ == "__main__":
    unittest.main()
