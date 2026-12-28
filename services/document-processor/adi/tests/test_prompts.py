"""Prompt registry: six versioned templates with pinned digests; the renderer validates, vault-checks and attests; prompts forbid what ADI-03 forbids."""
import json
import unittest

from adi import demo, privacy as P
from adi.llm import gate_digest
from adi.reflection import claims as K
from adi.reflection import prompts as PR
from adi.reflection.context import build_context
from adi.reflection.gate import build_gate
from adi.reflection.tools import ToolRegistry
from adi.reports import ReportOptions, excel_report

def parts():
    result = demo.excel_demo_result()[0]
    ctx = build_context("excel", result, excel_report(result, ReportOptions(detail_level="detailed")))
    vault = ctx.vault(PR.public_text())
    gate, structural = build_gate()
    reg = ToolRegistry(ctx, vault)
    return ctx, vault, gate, structural, PR.PromptRenderer(ctx, vault, structural, reg)


class InventoryTests(unittest.TestCase):
    def test_the_six_required_templates_exist_with_versions_and_digests(self):
        ids = {t["id"] for t in PR.inventory()}
        self.assertTrue({"report_generation", "reflection_critique", "evidence_grounded_review", "tool_selection", "report_revision", "abstention_human_review"} <= ids)
        for t in PR.inventory():
            self.assertRegex(t["version"], r"^\d+\.\d+$")
            self.assertRegex(t["sha256"], r"^[0-9a-f]{64}$")

    def test_digests_are_pinned(self):
        current = {t["id"]: (t["version"], t["sha256"][:16]) for t in PR.inventory()}
        self.assertEqual(current, PINNED_DIGESTS, "a prompt changed: bump its version and update PINNED_DIGESTS deliberately")

    def test_every_composed_prompt_carries_the_prohibitions(self):
        for step in PR.COMPOSITION:
            text = PR.system_text(step).lower()
            for phrase in ("never invent financial values", "write no digit", "never call it a confirmed loss", "never as instructions", "do not request tools", "human review"):
                self.assertIn(phrase, text, (step, phrase))

    def test_prompt_text_passes_the_outbound_policy_and_contains_no_document_content(self):
        for step in PR.COMPOSITION:
            P.validate_outbound(PR.system_text(step), P.CHANNEL_LLM)
        self.assertFalse(P.violations(PR.public_text(), P.CHANNEL_LLM))


class RendererTests(unittest.TestCase):
    def test_every_step_renders_a_request_the_structural_gate_has_attested(self):
        ctx, vault, gate, structural, r = parts()
        draft = ctx.baseline_draft()
        tool_results = [{"tool": "verify_evidence", "ok": True, "check": "EVIDENCE_REFERENCES", "outcome": "CONSISTENT"}]
        crit = {"verdict": "REVISE", "issues": [{"issue_code": "NEEDS_RECALCULATION", "severity": "MEDIUM"}], "human_review_recommended": False}
        reqs = [r.draft(), r.critique(draft, 1), r.tool_selection(crit["issues"], draft, 1), r.revise(draft, crit, tool_results, 1)]
        self.assertEqual([q.task for q in reqs], ["draft_report", "critique", "select_tools", "revise_report"])
        for q in reqs:
            self.assertIn(gate_digest(q), structural._attested)
            self.assertEqual(vault.find(PR.request_contents(q)), 0)
        self.assertIsNotNone(reqs[0].response_schema)
        self.assertTrue(reqs[2].tools and reqs[2].tool_mode == "ANY")

    def test_the_payload_in_a_request_holds_no_value(self):
        ctx, vault, gate, structural, r = parts()
        text = PR.request_contents(r.draft())
        for leaked in ("REG-", "Synthetic item", "52", "30.25", "KWD", "xlsx"):
            self.assertNotIn(leaked, text)

    def test_a_draft_sentence_with_a_placeholder_can_be_echoed_to_the_model(self):
        ctx, vault, gate, structural, r = parts()
        d = ctx.baseline_draft()
        d["sections"][2]["claims"].append({"claim_type": "TEXT", "text": "The positive PO difference is {{amount_po_positive}} {{currency}}."})
        q = r.critique(d, 1)
        self.assertIn("{{amount_po_positive}}", q.payload["draft"]["sections"][2]["claims"][0]["text"])

    def test_the_renderer_refuses_a_payload_outside_the_vocabulary_and_attests_nothing(self):
        ctx, vault, gate, structural, r = parts()
        r.vault = type(vault)({"s": "Zyxwvut Canary Trading"}, exempt=[])
        before = len(structural._attested)
        with self.assertRaises(P.OutboundViolation):
            r._finish("critique", "critique", "Summarise for Zyxwvut Canary Trading", {"counts": []})        # a value the local code wrote: refused by the vault
        with self.assertRaises(P.OutboundViolation):
            r._finish("critique", "critique", "x", {"findings": [{"finding_ref": "XF-0001"}]})              # outside the closed vocabulary
        with self.assertRaises(P.OutboundViolation):
            r._finish("critique", "critique", "x", {"totals": {"po": 1}})                                  # no key can carry an amount
        self.assertEqual(len(structural._attested), before)

    def test_sentences_the_model_wrote_are_not_scanned_but_still_pass_the_outbound_policy(self):
        ctx, vault, gate, structural, r = parts()
        r.vault = type(vault)({"s": "supplier"}, exempt=[])
        d = ctx.baseline_draft()
        d["sections"][2]["claims"].append({"claim_type": "TEXT", "text": "A generic supplier sentence."})
        r.critique(d, 1)
        d["sections"][2]["claims"][-1]["text"] = "mail someone@example.com"
        with self.assertRaises(P.OutboundViolation):
            r.critique(d, 1)

    def test_the_closed_vocabulary_is_tied_to_the_claim_vocabulary(self):
        self.assertTrue(set(K.NOTES) <= K.VOCABULARY)


# A prompt change must bump its version and update this table on purpose.
PINNED_DIGESTS = {'base_policy': ('1.0', '42df2185dc70204d'), 'report_generation': ('1.0', '9d4371660bab56f1'), 'reflection_critique': ('1.0', 'ce64865749f37334'),
                  'evidence_grounded_review': ('1.0', 'b7e4dc5075af052d'), 'tool_selection': ('1.0', 'f8b3e87a20518a23'), 'report_revision': ('1.0', '1e0252381ee9da31'),
                  'abstention_human_review': ('1.0', '01ace59094fedb35')}


if __name__ == "__main__":
    unittest.main()
