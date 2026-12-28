"""The reflection context: what a model may see, what stays local, and that the canonical draft reproduces the deterministic report."""
import json
import unittest
from decimal import Decimal

from adi import demo, privacy as P
from adi.reflection import claims as K
from adi.reflection.context import build_context
from adi.reflection.vocab import validate_payload
from adi.reports import ManualFigure, ReportOptions, excel_report, pdf_report

RESULT = demo.excel_demo_result()[0]


def excel_ctx(detail="detailed", manual=None, **opts):
    b = excel_report(RESULT, ReportOptions(detail_level=detail, **opts), manual=manual)
    return build_context("excel", RESULT, b, manual=manual)


def pdf_ctx(name="mismatch", detail="detailed"):
    rep = demo.pdf_fixture(name)
    return build_context("pdf", rep, pdf_report(rep, ReportOptions(detail_level=detail)))


class ContextTests(unittest.TestCase):
    def test_the_payload_is_closed_vocabulary_and_passes_the_llm_channel(self):
        for ctx in (excel_ctx(), excel_ctx("summary"), pdf_ctx(), pdf_ctx("matched"), pdf_ctx("refused_document"), pdf_ctx("unsupported_pair")):
            payload = ctx.payload()
            validate_payload(payload)
            P.validate_outbound(payload, P.CHANNEL_LLM)

    def test_no_value_item_party_or_file_reaches_the_payload(self):
        ctx = excel_ctx(manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        text = json.dumps(ctx.payload())
        vault = ctx.vault()
        self.assertEqual(vault.find(text), 0)
        for leaked in ("REG-0005", "Synthetic item", "SYNTHETIC-REG", "30.25", "52", "18.75", "Synthetic test company", "XF-0", "Data!E6"):
            self.assertNotIn(leaked, text)

    def test_the_vault_would_catch_the_values_if_a_builder_ever_copied_them(self):
        ctx = excel_ctx()
        vault = ctx.vault()
        for leak in ("REG-0005", "Synthetic item 5", "+52.000", "30.250", "SYNTHETIC-REG-A.xlsx"):
            self.assertGreaterEqual(vault.find("the finding says " + leak), 1, leak)

    def test_findings_have_opaque_references_and_a_local_only_map(self):
        ctx = excel_ctx()
        f = ctx.findings[0]
        self.assertRegex(f.ref, r"^FND-\d{3}$")
        self.assertRegex(f.source_id, r"^XF-\d{4}$")
        self.assertEqual(ctx.finding(f.ref).source_id, f.source_id)
        self.assertEqual(len({x.ref for x in ctx.findings}), len(ctx.findings))
        self.assertTrue(all(x.evidence_ref.startswith("EVD-") for x in ctx.findings if x.evidence != "NOT_REQUIRED"))
        self.assertEqual({x.listable for x in ctx.findings[:5]}, {True})

    def test_placeholders_are_local_values_and_only_their_names_are_sent(self):
        ctx = excel_ctx()
        self.assertEqual(ctx.placeholders["amount_po_positive"], "+52.000")
        self.assertEqual(ctx.placeholders["matched"], "97")
        self.assertIn("amount_po_positive", ctx.payload()["placeholders"])
        self.assertNotIn("+52.000", json.dumps(ctx.payload()))

    def test_the_canonical_draft_validates_and_reproduces_the_deterministic_text(self):
        for ctx in (excel_ctx(), excel_ctx("summary"), excel_ctx(language="ar"), excel_ctx(manual=ManualFigure("XR-AMT-PO", Decimal("53"))), pdf_ctx(), pdf_ctx("matched", "summary"),
                    pdf_ctx("refused_document"), pdf_ctx("unsupported_pair")):
            chk = K.validate_draft(ctx.baseline_draft(), ctx)
            self.assertTrue(chk.ok, chk.errors)
            self.assertEqual(ctx.bundle.layout.compose(chk.segment_ids, chk.finding_source_ids)[0], ctx.bundle.text)

    def test_the_payload_stays_within_the_channel_size_limit_for_a_large_result(self):
        import copy
        big = copy.deepcopy(RESULT)
        ctx = excel_ctx(max_findings=50)
        self.assertLess(len(json.dumps(ctx.payload())), 5500)
        self.assertLessEqual(len(ctx.payload()["findings"]), 20)


if __name__ == "__main__":
    unittest.main()
