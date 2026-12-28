"""Outbound leakage prevention with synthetic canary values: the allowlist, the closed vocabulary and the vault each refuse independently."""
import unittest

from adi import demo, privacy as P
from adi.reflection.vault import ConfidentialVault
from adi.reflection.vocab import validate_payload

# canaries: values that must never reach a model. They are made up and appear nowhere in real data.
CANARY_SUPPLIER = "Zyxwvut Canary Trading"
CANARY_ITEM = "CNRY-77031"
CANARY_AMOUNT = "7421.375"
SOURCE = {"documents": {"a": {"display_name": "CANARY-PO-2026.xlsx", "identity": {"organization_label": CANARY_SUPPLIER}}},
          "findings": [{"item": {"key": CANARY_ITEM, "description": {"a": "Canary widget alpha"}}, "values": {"a": {"raw": "7,421.375", "normalized": CANARY_AMOUNT}},
                        "status": "MISMATCH", "note": None}],
          "summary": {"count": 97, "ratio": True}}
EXEMPT = ["MISMATCH", "true", "false"]


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.vault = ConfidentialVault(SOURCE, exempt=EXEMPT)

    def test_every_canary_form_is_detected(self):
        for text in ("supplier is zyxwvut  canary trading.", "item " + CANARY_ITEM, "total 7421.375", "total 7,421.375 KWD", "total 7421.3750", "canary widget alpha", "CANARY-PO-2026.xlsx"):
            self.assertGreaterEqual(self.vault.find(text), 1, text)
            with self.assertRaises(P.OutboundViolation):
                self.vault.check(text)

    def test_public_words_and_small_counts_are_not_literals(self):
        for text in ('{"status":"MISMATCH","mandatory":true}', "97 findings", "there are 3 categories", "canary"):
            self.assertEqual(self.vault.find(text), 0, text)

    def test_a_literal_inside_a_longer_word_is_not_a_hit(self):
        self.assertEqual(self.vault.find("nonCNRY-770319x"), 0)

    def test_the_vault_is_built_from_the_whole_result_so_a_new_field_is_covered(self):
        v = ConfidentialVault({"brand_new_field": {"deep": ["Hidden Codeword Quux"]}}, exempt=[])
        self.assertEqual(v.find("please mention hidden codeword quux"), 1)

    def test_real_demo_result_is_covered(self):
        result, _ = demo.excel_demo_result()
        v = ConfidentialVault(result, exempt=["MISMATCH"])
        self.assertGreater(len(v), 50)
        self.assertGreaterEqual(v.find("item REG-0005 differs by 30.250"), 2)


class VocabularyTests(unittest.TestCase):
    OK = {"task": "draft_report", "language": "en", "workflow": "excel_reconciliation", "verification": "PASS",
          "findings": [{"finding_ref": "FND-001", "category": "FINANCIAL_DIFFERENCE", "status": "MISMATCH", "rule_id": "XR-AMT-PO", "evidence": "VERIFIED", "listable": True}],
          "counts": [{"category": "FINANCIAL_DIFFERENCE", "status": "MISMATCH", "n": 2}], "placeholders": ["matched", "amount_po_positive"]}

    def test_a_closed_payload_is_accepted(self):
        validate_payload(self.OK)

    def test_each_kind_of_leak_is_refused(self):
        import copy
        cases = {"an amount key": ("totals", {"po": 52}), "item name in an enum field": ("category", "Canary widget alpha"), "file name": ("workflow", "PO-2026.xlsx"),
                 "decimal": ("n", 52.5), "finding id of the agent": ("finding_ref", "XF-0001"), "cell reference": ("evidence_ref", "Data!E6"),
                 "sentence in a status": ("status", "the supplier shorted us")}
        for label, (key, value) in cases.items():
            p = copy.deepcopy(self.OK)
            if key in ("totals",):
                p[key] = value
            elif key == "n":
                p["counts"][0]["n"] = value
            elif key in ("finding_ref", "category", "status", "evidence_ref"):
                p["findings"][0][key] = value
            else:
                p[key] = value
            with self.assertRaises(P.OutboundViolation, msg=label):
                validate_payload(p)

    def test_the_llm_channel_has_no_key_for_values(self):
        for k in ("totals", "difference", "amount", "item_name", "supplier", "file_name", "raw", "normalized"):
            self.assertNotIn(k, P.LLM_PAYLOAD_KEYS)
        self.assertEqual(P.violations({"difference": "30.25"}, P.CHANNEL_LLM), ["KEY_NOT_ALLOWLISTED"])

    def test_free_text_is_only_allowed_under_the_text_key(self):
        validate_payload({"draft": {"sections": [{"section": "notes", "claims": [{"claim_type": "TEXT", "text": "A short descriptive sentence."}]}]}})
        with self.assertRaises(P.OutboundViolation):
            validate_payload({"draft": {"sections": [{"section": "A short descriptive sentence.", "claims": []}]}})


if __name__ == "__main__":
    unittest.main()
