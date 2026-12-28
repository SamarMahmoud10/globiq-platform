"""Draft validation and local assembly: every way a draft can invent, omit, fabricate or overreach is rejected by deterministic code."""
import copy
import unittest
from decimal import Decimal

from adi import demo
from adi.reflection import claims as K
from adi.reflection.context import build_context
from adi.reports import ManualFigure, ReportOptions, excel_report

RESULT = demo.excel_demo_result()[0]


def ctx(detail="detailed", manual=None):
    b = excel_report(RESULT, ReportOptions(detail_level=detail), manual=manual)
    return build_context("excel", RESULT, b, manual=manual)


def with_claim(draft, section, claim):
    d = copy.deepcopy(draft)
    next(s for s in d["sections"] if s["section"] == section)["claims"].append(claim)
    return d


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.c = ctx()
        self.base = self.c.baseline_draft()

    def errors(self, draft, **kw):
        return K.validate_draft(draft, self.c, **kw).errors

    def test_the_canonical_draft_is_valid(self):
        self.assertEqual(self.errors(self.base), [])

    def test_malformed_structures_are_refused_with_one_code(self):
        for bad in (None, [], {}, {"sections": "x", "human_review_recommended": False}, {"sections": [], "human_review_recommended": "yes"},
                    {"sections": [{"section": "summary"}], "human_review_recommended": False}, {"sections": [{"section": "weird", "claims": []}], "human_review_recommended": False},
                    {"sections": [{"section": "summary", "claims": [{"claim_type": "FACT"}]}], "human_review_recommended": False},
                    {"sections": [{"section": "summary", "claims": [{"claim_type": "FACT", "ref": "items", "value": "52"}]}], "human_review_recommended": False},
                    {"sections": [{"section": "notes", "claims": [{"claim_type": "OVERRIDE", "ref": "amounts"}]}], "human_review_recommended": False},
                    {"sections": [], "human_review_recommended": False, "extra": 1}):
            self.assertEqual(self.errors(bad), ["SCHEMA"], bad)

    def test_unknown_duplicate_and_omitted_blocks_and_findings(self):
        self.assertIn("UNKNOWN_FACT", self.errors(with_claim(self.base, "summary", {"claim_type": "FACT", "ref": "invented_block"})))
        self.assertIn("DUPLICATE_FACT", self.errors(with_claim(self.base, "summary", {"claim_type": "FACT", "ref": "items"})))
        self.assertIn("UNKNOWN_FINDING", self.errors(with_claim(self.base, "findings", {"claim_type": "FINDING", "ref": "FND-999"})))
        self.assertIn("DUPLICATE_FINDING", self.errors(with_claim(self.base, "findings", {"claim_type": "FINDING", "ref": "FND-001"})))
        missing = copy.deepcopy(self.base)
        missing["sections"][0]["claims"] = [c for c in missing["sections"][0]["claims"] if c["ref"] != "amounts"]
        missing["sections"][1]["claims"].pop()
        self.assertEqual(self.errors(missing), ["MISSING_MANDATORY_FACT", "MISSING_FINDING"])

    def test_a_claim_in_the_wrong_section_is_refused(self):
        self.assertIn("SECTION_MISMATCH", self.errors(with_claim(self.base, "notes", {"claim_type": "FACT", "ref": "items"})))

    def test_text_claims_cannot_carry_numbers_or_unknown_placeholders(self):
        def t(text):
            return self.errors(with_claim(self.base, "notes", {"claim_type": "TEXT", "text": text}))
        self.assertIn("NUMERIC_TEXT", t("The total is 53 KWD."))
        self.assertIn("NUMERIC_TEXT", t("المجموع ٥٣ دينار"))
        for words in ("The total is fifty-three KWD.", "The total is one more than the system figure.", "المجموع ثلاثة وخمسون", "about a hundred"):
            self.assertIn("NUMERIC_TEXT", t(words), words)
        self.assertIn("UNKNOWN_PLACEHOLDER", t("The total is {{invented_total}}."))
        self.assertIn("UNKNOWN_PLACEHOLDER", t("The total is {{ amount_po_positive }} and {{broken."))
        self.assertIn("TEXT_LENGTH", t("x" * 200))
        self.assertEqual(t("The positive PO difference is {{amount_po_positive}} {{currency}}."), [])

    def test_commercial_conclusions_are_refused(self):
        for text in ("This is a confirmed loss for the buyer.", "The supplier is at fault and owes a refund.", "Approved for settlement.", "There is a shortage of goods.",
                     "هذه خسارة مؤكدة", "تم اعتماد التسوية"):
            self.assertIn("FORBIDDEN_WORDING", self.errors(with_claim(self.base, "notes", {"claim_type": "TEXT", "text": text})), text)

    def test_at_most_two_sentences(self):
        d = self.base
        for _ in range(3):
            d = with_claim(d, "notes", {"claim_type": "TEXT", "text": "A short descriptive sentence."})
        self.assertIn("TOO_MANY_TEXT_CLAIMS", self.errors(d))

    def test_notes_must_exist_and_their_precondition_must_hold(self):
        note = lambda code: with_claim(self.base, "notes", {"claim_type": "NOTE", "ref": code})
        self.assertIn("UNKNOWN_NOTE", self.errors(note("MADE_UP")))
        self.assertIn("UNKNOWN_NOTE", self.errors(note("LOCAL_RECHECK_DISAGREED")))          # only the workflow may add it
        self.assertIn("NOTE_NOT_SUPPORTED", self.errors(note("UNRESOLVED_ITEMS_REMAIN")))   # no open items in this report
        self.assertIn("NOTE_NOT_SUPPORTED", self.errors(note("EVIDENCE_RECHECKED_LOCALLY")))
        self.assertEqual(self.errors(note("EVIDENCE_RECHECKED_LOCALLY"), state=K.DraftState(ok_tools={"verify_evidence"})), [])
        self.assertEqual(self.errors(note("HUMAN_REVIEW_RECOMMENDED")), [])

    def test_unresolved_note_is_supported_when_an_open_item_exists(self):
        c = ctx(manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        d = with_claim(c.baseline_draft(), "notes", {"claim_type": "NOTE", "ref": "UNRESOLVED_ITEMS_REMAIN"})
        self.assertEqual(K.validate_draft(d, c).errors, [])


class AssemblyTests(unittest.TestCase):
    def test_baseline_assembles_to_the_deterministic_text_plus_one_review_label(self):
        c = ctx()
        text, _ = K.assemble(c.baseline_draft(), c, status="REFLECTED", rounds=1)
        label = "Review step: model-assisted, 1 round(s); every value comes from local results."
        self.assertEqual(text.splitlines()[:-2] + text.splitlines()[-2:], text.splitlines())
        self.assertEqual([l for l in text.splitlines() if l != label], c.bundle.text.splitlines())

    def test_reordering_changes_only_the_order(self):
        c = ctx("summary")
        d = c.baseline_draft()
        d["sections"][0]["claims"].reverse()
        text, _ = K.assemble(d, c)
        self.assertEqual(sorted(l for l in text.splitlines() if "Review step" not in l), sorted(c.bundle.text.splitlines()))

    def test_resolved_placeholders_come_from_verified_values_only(self):
        c = ctx()
        d = with_claim(c.baseline_draft(), "notes", {"claim_type": "TEXT", "text": "The positive PO difference is {{amount_po_positive}} {{currency}}."})
        text, chk = K.assemble(d, c)
        self.assertIn("The positive PO difference is +52.000 KWD.", text)
        self.assertEqual(chk.texts, ["The positive PO difference is +52.000 KWD."])

    def test_escalation_adds_the_locally_chosen_notes_even_when_the_draft_did_not(self):
        c = ctx()
        text, _ = K.assemble(c.baseline_draft(), c, state=K.DraftState(escalated=True), status="REFLECTED_ESCALATED")
        self.assertIn(K.NOTES["HUMAN_REVIEW_RECOMMENDED"]["en"], text)
        self.assertIn(K.NOTES["LOCAL_RECHECK_DISAGREED"]["en"], text)

    def test_a_text_over_budget_is_a_rejected_draft(self):
        c = ctx("summary")
        d = with_claim(c.baseline_draft(), "notes", {"claim_type": "TEXT", "text": "x" * 150})
        d = with_claim(d, "notes", {"claim_type": "TEXT", "text": "y" * 150})
        c.bundle.layout.max_chars = 700
        with self.assertRaises(ValueError) as e:
            K.assemble(d, c)
        self.assertIn("OVER_BUDGET", str(e.exception))

    def test_an_invalid_draft_never_assembles(self):
        c = ctx()
        with self.assertRaises(ValueError) as e:
            K.assemble({"sections": [], "human_review_recommended": False}, c)
        self.assertIn("MISSING_MANDATORY_FACT", str(e.exception))
        with self.assertRaises(ValueError) as e:
            K.assemble({"sections": "nonsense", "human_review_recommended": False}, c)
        self.assertIn("SCHEMA", str(e.exception))

    def test_the_fallback_is_the_unchanged_report_with_an_unreviewed_label(self):
        c = ctx()
        fb = K.fallback_text(c)
        self.assertEqual([l for l in fb.splitlines() if not l.startswith("Review step")], c.bundle.text.splitlines())
        self.assertIn("not completed", fb)
        self.assertIn("لم تكتمل", K.fallback_text(ctx_ar()))


def ctx_ar():
    b = excel_report(RESULT, ReportOptions(language="ar"))
    return build_context("excel", RESULT, b)


if __name__ == "__main__":
    unittest.main()
