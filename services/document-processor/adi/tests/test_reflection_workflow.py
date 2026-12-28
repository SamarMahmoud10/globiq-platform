"""The bounded reflection workflow: success, repair, tools, escalation, every termination condition, and the fallback that keeps the deterministic report."""
import copy
import json
import unittest
from decimal import Decimal

from adi import config as C
from adi import demo
from adi.llm import GeminiAdapter
from adi.reflection import claims as K
from adi.reflection import workflow as W
from adi.reflection.context import build_context
from adi.reports import ManualFigure, ReportOptions, excel_report, pdf_report
from adi.tests.support import FakeGeminiClient, HttpError, NoNetworkTestCase, ScriptedLLM

RESULT = demo.excel_demo_result()[0]
ACCEPT = {"verdict": "ACCEPT", "issues": [], "human_review_recommended": False}


def cfg(**over):
    env = {"LLM_ENABLED": "true", "LLM_API_KEY": "dummy-llm-key-not-real-0006", "LLM_MODEL": "test-model-name", "REFLECTION_ENABLED": "true", "MAX_REFLECTION_ITERATIONS": "2",
           "LLM_MAX_CALLS_PER_WORKFLOW": "12"}
    env.update(over)
    return C.load_config(env)


def excel_ctx(detail="detailed", manual=None, source=None, lang="en"):
    b = excel_report(RESULT, ReportOptions(detail_level=detail, language=lang), manual=manual)
    return build_context("excel", source if source is not None else RESULT, b, manual=manual)


def text_claim(draft, text):
    d = copy.deepcopy(draft)
    d["sections"][2]["claims"].append({"claim_type": "TEXT", "text": text})
    return d


def reordered(ctx):
    d = ctx.baseline_draft()
    d["sections"][0]["claims"].reverse()
    return d


def issue(code, severity="MEDIUM", **kw):
    return {"verdict": "REVISE", "issues": [dict({"issue_code": code, "severity": severity}, **kw)], "human_review_recommended": False}


def run(ctx, script, **over):
    llm = ScriptedLLM(script)
    out = W.run_reflection(ctx, cfg(**over), llm=llm)
    return out, llm


class SuccessPathTests(NoNetworkTestCase):
    def test_a_correct_report_needs_no_correction(self):
        ctx = excel_ctx()
        out, llm = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
        self.assertEqual((out.status, out.reason, out.rounds, out.llm_calls), (W.REFLECTED, "ACCEPTED", 0, 2))
        self.assertTrue(out.reviewed)
        self.assertEqual([l for l in out.text.splitlines() if not l.startswith("Review step")], ctx.bundle.text.splitlines())
        self.assertIn("Review step: model-assisted, 0 round(s)", out.text)
        self.assertEqual(out.deterministic_text, ctx.bundle.text)

    def test_an_omitted_mandatory_block_is_repaired(self):
        ctx = excel_ctx()
        bad = ctx.baseline_draft()
        bad["sections"][0]["claims"] = [c for c in bad["sections"][0]["claims"] if c["ref"] != "open_items"]
        out, llm = run(ctx, {"draft_report": [bad], "revise_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
        self.assertEqual((out.status, out.rounds, out.llm_calls), (W.REFLECTED, 1, 3))            # draft, revision, closing critique: the invalid draft needed no model critique
        self.assertEqual([r.task for r in llm.requests], ["draft_report", "revise_report", "critique"])
        self.assertIn("MISSING_MANDATORY_FACT", json.dumps(llm.requests[1].payload["critique"]))
        self.assertIn("*Open for review*: none", out.text)

    def test_an_invented_number_in_prose_is_rejected_and_never_reaches_the_report(self):
        ctx = excel_ctx()
        bad = text_claim(ctx.baseline_draft(), "The system total should be 53 KWD.")
        out, _ = run(ctx, {"draft_report": [bad], "revise_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
        self.assertEqual(out.status, W.REFLECTED)
        self.assertNotIn("53", out.text)
        self.assertIn("+52.000", out.text)

    def test_the_arabic_report_is_reflected_too(self):
        ctx = excel_ctx(lang="ar")
        out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
        self.assertEqual(out.status, W.REFLECTED)
        self.assertIn("خطوة المراجعة", out.text)

    def test_pdf_reports_use_the_same_workflow(self):
        for name in ("mismatch", "matched", "refused_document"):
            rep = demo.pdf_fixture(name)
            ctx = build_context("pdf", rep, pdf_report(rep, ReportOptions(detail_level="detailed")))
            out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
            self.assertEqual(out.status, W.REFLECTED, name)
            self.assertEqual([l for l in out.text.splitlines() if not l.startswith("Review step")], ctx.bundle.text.splitlines())


class ToolPathTests(NoNetworkTestCase):
    def test_the_critique_can_request_a_local_recalculation_and_the_report_stays_the_same(self):
        ctx = excel_ctx("summary", manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        base = ctx.baseline_draft()
        revised = copy.deepcopy(base)
        revised["sections"][2]["claims"] = [{"claim_type": "NOTE", "ref": "RECALCULATED_LOCALLY"}, {"claim_type": "NOTE", "ref": "UNRESOLVED_ITEMS_REMAIN"}]
        out, llm = run(ctx, {"draft_report": [base], "critique": [issue("NEEDS_RECALCULATION"), ACCEPT], "select_tools": [[("recalculate_total", {"rule_id": "XR-AMT-PO"})]],
                             "revise_report": [revised]})
        self.assertEqual((out.status, out.rounds, out.tool_executions, out.llm_calls), (W.REFLECTED, 1, 1, 5))
        self.assertIn("+52.000 (2)", out.text)                                           # the system figure is not changed to the manual one
        self.assertIn("difference +1.000 KWD UNRESOLVED", out.text)
        self.assertIn("Totals were recalculated locally", out.text)
        results = llm.requests[3].payload["tool_results"]
        self.assertEqual({(r["tool"], r["check"], r["outcome"]) for r in results},
                         {("recalculate_total", "FINANCIAL_TOTALS", "CONSISTENT"), ("recalculate_total", "MANUAL_FIGURE", "UNRESOLVED_DIFFERENCE_REMAINS")})
        self.assertNotIn("53", json.dumps([r.payload for r in llm.requests]))

    def test_a_note_that_claims_a_check_that_never_ran_is_rejected(self):
        ctx = excel_ctx()
        bad = ctx.baseline_draft()
        bad["sections"][2]["claims"].append({"claim_type": "NOTE", "ref": "RECALCULATED_LOCALLY"})
        out, _ = run(ctx, {"draft_report": [bad], "revise_report": [ctx.baseline_draft()], "critique": [ACCEPT]})
        self.assertEqual(out.status, W.REFLECTED)
        self.assertNotIn("recalculated", out.text)

    def test_a_local_recheck_that_disagrees_escalates_and_the_figures_stay(self):
        tampered = copy.deepcopy(RESULT)
        next(x for x in tampered["financial_summary"]["fields"] if x["rule_id"] == "XR-AMT-PO")["positive_total"] = "53"
        ctx = excel_ctx(source=tampered)
        out, llm = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [issue("NEEDS_RECALCULATION", "HIGH")], "select_tools": [[("recalculate_total", {"rule_id": "XR-AMT-PO"})]]})
        self.assertEqual((out.status, out.reason, out.llm_calls), (W.ESCALATED, "TOOL_DISAGREEMENT", 3))
        self.assertIn(K.NOTES["LOCAL_RECHECK_DISAGREED"]["en"], out.text)
        self.assertIn(K.NOTES["HUMAN_REVIEW_RECOMMENDED"]["en"], out.text)
        self.assertIn("+52.000", out.text)
        self.assertIn("human review is required", out.text)

    def test_unauthorised_repeated_and_malformed_tool_requests_are_refused_and_the_run_continues(self):
        ctx = excel_ctx()
        req = [("send_whatsapp", {"to": "x"}), ("verify_evidence", {"path": "C:\\x"}), ("verify_matched_records", {}), ("verify_matched_records", {}), ("check_quantity_consistency", {"finding_ref": "FND-001"})]
        out, llm = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [issue("INCONSISTENT_STATUS"), ACCEPT], "select_tools": [req], "revise_report": [reordered(ctx)]})
        self.assertEqual(out.status, W.REFLECTED)
        self.assertEqual(out.tool_executions, 1)
        self.assertEqual(out.tool_refusals, ["UNKNOWN_TOOL", "BAD_ARGUMENTS", "TOOL_LIMIT", "TOOL_LIMIT"])


class TerminationTests(NoNetworkTestCase):
    def assert_fallback(self, out, ctx, reason):
        self.assertEqual((out.status, out.reason), (W.FALLBACK, reason))
        self.assertFalse(out.reviewed)
        self.assertEqual(out.deterministic_text, ctx.bundle.text)
        self.assertEqual([l for l in out.text.splitlines() if not l.startswith("Review step")], ctx.bundle.text.splitlines())
        self.assertIn("Review step: not completed. This is the unchanged deterministic report.", out.text)

    def test_iteration_exhaustion_falls_back_to_the_unchanged_report(self):
        ctx = excel_ctx("summary")
        variants = []
        for i in range(4):
            d = ctx.baseline_draft()
            d["sections"][0]["claims"] = d["sections"][0]["claims"][i:] + d["sections"][0]["claims"][:i]
            variants.append(d)
        out, llm = run(ctx, {"draft_report": [variants[0]], "critique": [issue("ORGANIZATION")], "revise_report": variants[1:]}, MAX_REFLECTION_ITERATIONS="2")
        self.assert_fallback(out, ctx, "MAX_ITERATIONS")
        self.assertEqual((out.rounds, out.llm_calls), (2, 6))          # draft, two (critique + revision) rounds, a closing critique that still finds an issue: no third revision

    def test_a_revision_that_repeats_an_earlier_draft_stops_the_loop(self):
        ctx = excel_ctx("summary")
        out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [issue("CLARITY")], "revise_report": [ctx.baseline_draft()]})
        self.assert_fallback(out, ctx, "NO_PROGRESS")

    def test_the_call_budget_is_a_hard_cap(self):
        ctx = excel_ctx("summary")
        out, llm = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [issue("ORGANIZATION")], "revise_report": [reordered(ctx)]}, LLM_MAX_CALLS_PER_WORKFLOW="4", MAX_REFLECTION_ITERATIONS="5")
        self.assertLessEqual(len(llm.requests), 4)
        self.assertEqual(out.status, W.FALLBACK)
        self.assertEqual(out.reason, "BUDGET_EXHAUSTED")

    def test_an_invalid_draft_that_stays_invalid_ends_in_fallback_not_in_a_wrong_report(self):
        ctx = excel_ctx()
        bad = text_claim(ctx.baseline_draft(), "The supplier owes a refund of {{amount_po_positive}}.")
        out, _ = run(ctx, {"draft_report": [bad], "revise_report": [text_claim(ctx.baseline_draft(), "A confirmed loss occurred."), text_claim(ctx.baseline_draft(), "There is a shortage."),
                                                                 text_claim(ctx.baseline_draft(), "Fault lies with the supplier.")]})
        self.assert_fallback(out, ctx, "MAX_ITERATIONS")
        self.assertNotIn("refund", out.text)

    def test_a_critique_that_cannot_be_read_ends_in_fallback(self):
        ctx = excel_ctx()
        for bad in ({"verdict": "MAYBE", "issues": [], "human_review_recommended": False}, {"verdict": "ACCEPT"}, {"verdict": "ACCEPT", "issues": [{"issue_code": "OTHER", "severity": "LOW", "ref": "FND-999"}],
                                                                                                                  "human_review_recommended": False}):
            out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [bad]})
            self.assert_fallback(out, ctx, "CRITIQUE_INVALID")

    def test_the_critique_can_escalate_and_the_result_asks_for_a_person(self):
        ctx = excel_ctx()
        out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [{"verdict": "ESCALATE", "issues": [{"issue_code": "OTHER", "severity": "HIGH"}], "human_review_recommended": True}]})
        self.assertEqual((out.status, out.reason), (W.ESCALATED, "CRITIQUE_ESCALATED"))
        self.assertIn(K.NOTES["HUMAN_REVIEW_RECOMMENDED"]["en"], out.text)
        self.assertNotIn(K.NOTES["LOCAL_RECHECK_DISAGREED"]["en"], out.text)

    def test_an_accept_with_a_medium_issue_is_not_an_accept(self):
        ctx = excel_ctx("summary")
        out, _ = run(ctx, {"draft_report": [ctx.baseline_draft()], "critique": [{"verdict": "ACCEPT", "issues": [{"issue_code": "CLARITY", "severity": "MEDIUM"}], "human_review_recommended": False}],
                           "revise_report": [reordered(ctx)]}, MAX_REFLECTION_ITERATIONS="1")
        self.assertEqual(out.status, W.FALLBACK)


class FailureTests(NoNetworkTestCase):
    def test_provider_failures_keep_the_deterministic_report(self):
        for exc, code in ((TimeoutError("slow"), "LLM_TIMEOUT"), (HttpError(503), "LLM_UNAVAILABLE"), (HttpError(429), "LLM_RATE_LIMITED"), (HttpError(400), "LLM_PROVIDER_ERROR")):
            ctx = excel_ctx()
            out = W.run_reflection(ctx, cfg(), llm=ScriptedLLM({"draft_report": [__import__("adi.llm").llm.LLMError(code, "x")]}))
            self.assertEqual((out.status, out.reason, out.llm_calls), (W.FALLBACK, "LLM_ERROR:" + code, 1))
            self.assertEqual(out.deterministic_text, ctx.bundle.text)

    def test_through_the_real_adapter_a_timeout_is_retried_then_reported(self):
        ctx = excel_ctx()
        client = FakeGeminiClient([TimeoutError("slow")] * 3)
        sleeps = []
        out = W.run_reflection(ctx, cfg(), client_factory=lambda c: client, sleep=sleeps.append)
        self.assertEqual((out.status, out.reason), (W.FALLBACK, "LLM_ERROR:LLM_TIMEOUT"))
        self.assertEqual((len(client.requests), sleeps), (3, [2, 4]))

    def test_malformed_structured_responses_fall_back(self):
        for answer in ("this is not json", "[]"):
            ctx = excel_ctx()
            out = W.run_reflection(ctx, cfg(), client_factory=lambda c: FakeGeminiClient([answer]))
            self.assertEqual(out.status, W.FALLBACK)
            self.assertIn(out.reason, ("LLM_ERROR:LLM_BAD_RESPONSE", "LLM_ERROR:LLM_SECURITY_GATE_BLOCK"))      # the structural gate refuses a non-object answer before it is parsed

    def test_a_draft_that_is_not_an_object_falls_back(self):
        ctx = excel_ctx()
        out = W.run_reflection(ctx, cfg(), client_factory=lambda c: FakeGeminiClient([json.dumps({"sections": "nonsense"})] + ["{}"] * 8))
        self.assertEqual(out.status, W.FALLBACK)

    def test_an_unconfigured_run_makes_no_call(self):
        ctx = excel_ctx()
        for over in ({"LLM_API_KEY": ""}, {"LLM_MODEL": ""}):
            llm = ScriptedLLM({"draft_report": [ctx.baseline_draft()]})
            out = W.run_reflection(ctx, cfg(**over), llm=llm)
            self.assertEqual(llm.requests, [])
            self.assertTrue(out.reason.startswith("NOT_CONFIGURED"), out.reason)
        off = C.load_config({})
        out = W.run_reflection(ctx, off, llm=ScriptedLLM({"draft_report": [{}]}))
        self.assertEqual((out.status, out.llm_calls), (W.FALLBACK, 0))

    def test_the_full_run_through_the_real_adapter_records_usage_security_and_prompts(self):
        ctx = excel_ctx()
        client = FakeGeminiClient([{"text": json.dumps(ctx.baseline_draft()), "usage": (900, 200, 1100)}, {"text": json.dumps(ACCEPT), "usage": (1000, 20, 1020)}])
        out = W.run_reflection(ctx, cfg(LLM_INPUT_COST_PER_MTOK="1", LLM_OUTPUT_COST_PER_MTOK="4"), client_factory=lambda c: client)
        rec = out.record()
        self.assertEqual((out.status, out.llm_calls, rec["usage"]["input_tokens"], rec["usage"]["output_tokens"]), (W.REFLECTED, 2, 1900, 220))
        self.assertEqual(rec["usage"]["estimated_cost"], "0.00278")
        self.assertEqual(rec["security"]["unavailable"], "unavailable")                 # SentinelX did not inspect anything, and the record says so
        self.assertEqual(rec["security"]["adi-structural-policy"], "allow")
        self.assertEqual(len(rec["prompts"]), 7)
        self.assertNotIn("+52.000", json.dumps(rec))
        for r in client.requests:
            self.assertEqual(r["config"]["temperature"], 0.0)


if __name__ == "__main__":
    unittest.main()
