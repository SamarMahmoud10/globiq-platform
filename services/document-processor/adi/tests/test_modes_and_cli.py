"""The four execution modes end to end through the command line, selected only by environment variables: A deterministic, B deterministic + notification, C reflection without
notification, D reflection with optional notification. Plus the manual Gemini smoke test and the unreviewed-fallback send gate."""
import json
import unittest
from unittest import mock

from adi import __main__ as CLI
from adi import demo, reflect_commands as RC
from adi.notifications import Ledger
from adi.reflection import claims as K
from adi.reflection.context import build_context
from adi.reports import ReportOptions, excel_report
from adi.tests.support import FakeGeminiClient, HttpError
from adi.tests.test_flow_and_cli import CliBase

LLM_ON = {"LLM_ENABLED": "true", "LLM_API_KEY": "dummy-llm-key-not-real-0009", "LLM_MODEL": "test-model-name", "REFLECTION_ENABLED": "true"}
ACCEPT = json.dumps({"verdict": "ACCEPT", "issues": [], "human_review_recommended": False})


def baseline_json(**opts):
    result = demo.excel_demo_result()[0]
    return json.dumps(build_context("excel", result, excel_report(result, ReportOptions(**opts))).baseline_draft())


class ModesBase(CliBase):
    def reflect(self, argv, plan, **env):
        client = FakeGeminiClient(plan)
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            code, out = self.run_cli(argv, **env)
        return code, out, client

    @staticmethod
    def approve_hint(out):
        return [l for l in out.splitlines() if l.startswith("approve with")][0].split()[-1]


class ModeATests(ModesBase):
    def test_deterministic_processing_works_with_everything_else_off(self):
        code, out = self.run_cli(["preview", "excel", "--demo"], _configured=False)
        self.assertEqual(code, 0)
        self.assertIn("verification  PASS", out)

    def test_reflect_refuses_without_contacting_anything_and_says_why(self):
        client = FakeGeminiClient([])
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            code, out = self.run_cli(["reflect", "excel", "--demo"], _configured=False)
        self.assertEqual((code, client.requests), (CLI.EXIT_REFUSED, []))
        self.assertIn("REFLECTION NOT RUN", out)
        self.assertIn("LLM_DISABLED", out)
        self.assertIn("A: deterministic processing only", out)

    def test_config_reports_the_mode_and_what_blocks_reflection(self):
        code, out = self.run_cli(["config"], _configured=False)
        self.assertIn("mode          A: deterministic processing only", out)
        self.assertIn("reflection    not runnable", out)


class ModeBTests(ModesBase):
    def test_notification_without_any_llm_setting_still_works(self):
        d = self.digest(NOTIFICATION_PROVIDER="mock")
        code, out = self.run_cli(["send", "excel", "--demo", "--approve", d, "--send"], NOTIFICATION_PROVIDER="mock")
        self.assertEqual(code, 0, out)
        self.assertIn("outcome", out)
        self.assertEqual(len(Ledger(self.state).all()), 1)
        code, out = self.run_cli(["config"], NOTIFICATION_PROVIDER="mock")
        self.assertIn("mode          B: deterministic processing with notification, no LLM", out)

    def test_llm_credentials_present_but_llm_disabled_changes_nothing(self):
        d = self.digest(NOTIFICATION_PROVIDER="mock", LLM_API_KEY="dummy-llm-key-not-real-0009", LLM_MODEL="x")
        code, out = self.run_cli(["send", "excel", "--demo", "--approve", d, "--send"], NOTIFICATION_PROVIDER="mock", LLM_API_KEY="dummy-llm-key-not-real-0009", LLM_MODEL="x")
        self.assertEqual(code, 0, out)

    def test_pdf_agent_notification_without_llm(self):
        d = self.digest("pdf", NOTIFICATION_PROVIDER="mock")
        code, out = self.run_cli(["send", "pdf", "--demo", "--approve", d, "--send"], NOTIFICATION_PROVIDER="mock")
        self.assertEqual(code, 0, out)


class ModeCTests(ModesBase):
    ENV = dict(LLM_ON, NOTIFICATIONS_ENABLED="false")

    def test_reflection_without_notification(self):
        code, out, client = self.reflect(["reflect", "excel", "--demo"], [baseline_json(), ACCEPT], **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertIn("C: LLM-assisted reflection, no notification", out)
        self.assertIn("reflection    REFLECTED (ACCEPTED)", out)
        self.assertIn("Review step: model-assisted", out)
        self.assertIn("tokens        in 22 / out 14", out)
        self.assertEqual(len(client.requests), 2)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_an_approved_report_is_still_not_sent_when_notifications_are_disabled(self):
        _c, out, _ = self.reflect(["reflect", "excel", "--demo"], [baseline_json(), ACCEPT], **self.ENV)
        d = self.approve_hint(out)
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--approve", d, "--send"], [baseline_json(), ACCEPT], **self.ENV)
        self.assertIn("SKIPPED_DISABLED", out)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_the_run_record_has_no_report_text_or_values(self):
        path = self.state / "record.json"
        self.reflect(["reflect", "excel", "--demo", "--record", str(path)], [baseline_json(), ACCEPT], **self.ENV)
        rec = path.read_text(encoding="utf-8")
        self.assertEqual(json.loads(rec)["status"], "REFLECTED")
        for forbidden in ("+52.000", "REG-", "Synthetic"):
            self.assertNotIn(forbidden, rec)

    def test_the_manual_figure_reaches_the_report_and_stays_unresolved(self):
        res = demo.excel_demo_result()[0]
        code, out, client = self.reflect(["reflect", "excel", "--demo", "--manual-field", "po", "--manual-total", "53"], [None, ACCEPT], **self.ENV)
        # the draft must come from the context that includes the manual block, so ask for the canonical draft of that context
        from adi.reports import ManualFigure
        from decimal import Decimal
        m = ManualFigure("XR-AMT-PO", Decimal("53"))
        ctx = build_context("excel", res, excel_report(res, ReportOptions(), manual=m), manual=m)
        code, out, client = self.reflect(["reflect", "excel", "--demo", "--manual-field", "po", "--manual-total", "53"], [json.dumps(ctx.baseline_draft()), ACCEPT], **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertIn("difference +1.000 KWD UNRESOLVED", out)
        self.assertIn("+52.000 (2)", out)
        self.assertNotIn("53", json.dumps([r["contents"] for r in client.requests]))


class ModeDTests(ModesBase):
    ENV = dict(LLM_ON, NOTIFICATIONS_ENABLED="true", NOTIFICATION_PROVIDER="mock")

    def test_reflected_report_with_authorised_delivery(self):
        _c, out, _ = self.reflect(["reflect", "excel", "--demo"], [baseline_json(), ACCEPT], **self.ENV)
        d = self.approve_hint(out)
        self.assertIn("D: LLM-assisted reflection with optional authorised notification", out)
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--approve", d, "--send"], [baseline_json(), ACCEPT], **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(Ledger(self.state).all()), 1)

    def test_an_approval_of_the_deterministic_text_does_not_cover_the_reflected_text(self):
        deterministic = self.digest(**self.ENV)
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--approve", deterministic, "--send"], [baseline_json(), ACCEPT], **self.ENV)
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_nothing_is_sent_without_approval(self):
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--send"], [baseline_json(), ACCEPT], **self.ENV)
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertIn("NOT APPROVED", out)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_the_unreviewed_fallback_needs_its_own_confirmation_to_be_sent(self):
        down = [HttpError(503)] * 6
        code, out, _ = self.reflect(["reflect", "excel", "--demo"], down, **self.ENV)
        self.assertEqual(code, CLI.EXIT_UNREVIEWED)
        self.assertIn("UNREVIEWED", out)
        self.assertIn("Review step: not completed", out)
        d = self.approve_hint(out)
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--approve", d, "--send"], down, **self.ENV)
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertIn("--accept-unreviewed", out)
        self.assertEqual(Ledger(self.state).all(), [])
        code, out, _ = self.reflect(["reflect", "excel", "--demo", "--approve", d, "--send", "--accept-unreviewed"], down, **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(Ledger(self.state).all()), 1)

    def test_pdf_reflection_through_the_cli(self):
        rep = demo.pdf_demo_report()
        from adi.reports import pdf_report
        b = pdf_report(rep, ReportOptions())
        ctx = build_context("pdf", rep, b)
        code, out, _ = self.reflect(["reflect", "pdf", "--demo"], [json.dumps(ctx.baseline_draft()), ACCEPT], **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertIn("REFLECTED", out)


class ModeValidationTests(ModesBase):
    def test_incompatible_flags_are_reported_cleanly(self):
        code, out = self.run_cli(["config"], REFLECTION_ENABLED="true")
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertIn("LLM_ENABLED", out)
        code, out = self.run_cli(["config"], LLM_ENABLED="true", REFLECTION_ENABLED="true", LLM_MAX_CALLS_PER_WORKFLOW="2")
        self.assertEqual(code, CLI.EXIT_USAGE)

    def test_bad_manual_figures_are_usage_errors(self):
        for argv in (["preview", "excel", "--demo", "--manual-total", "53"], ["preview", "excel", "--demo", "--manual-field", "po", "--manual-total", "abc"],
                     ["preview", "excel", "--demo", "--manual-field", "po", "--manual-total", "NaN"], ["preview", "pdf", "--demo", "--manual-field", "po", "--manual-total", "1"]):
            code, out = self.run_cli(argv)
            self.assertEqual(code, CLI.EXIT_USAGE, argv)

    def test_a_manual_figure_for_an_uncompared_field_refuses_the_report(self):
        code, out = self.run_cli(["preview", "excel", "--demo", "--manual-field", "received", "--manual-total", "1"])
        self.assertEqual(code, CLI.EXIT_REFUSED)
        self.assertIn("MANUAL_FIGURE_COMPARABLE", out)


class SmokeTests(ModesBase):
    ENV = dict(LLM_ON)

    def test_without_authorisation_nothing_is_sent_and_the_plan_is_shown(self):
        client = FakeGeminiClient([])
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            code, out = self.run_cli(["llm-smoke"], **self.ENV)
        self.assertEqual((code, client.requests), (CLI.EXIT_NOT_APPROVED, []))
        self.assertIn("NOT SENT", out)
        self.assertIn("test-model-name", out)
        self.assertIn("synthetic", out)

    def test_unconfigured_is_refused(self):
        code, out = self.run_cli(["llm-smoke", "--authorize-live"], _configured=False)
        self.assertEqual(code, CLI.EXIT_REFUSED)
        self.assertIn("LLM_DISABLED", out)

    def test_authorised_run_makes_exactly_two_synthetic_requests(self):
        client = FakeGeminiClient(['{"ok": true}', {"text": None, "calls": [("smoke_echo", {"label": "ping"})]}])
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            code, out = self.run_cli(["llm-smoke", "--authorize-live"], **self.ENV)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(client.requests), 2)
        for r in client.requests:
            self.assertIn("synthetic connectivity test", r["contents"])
            self.assertNotIn("REG-", r["contents"])
        self.assertIn("structured_json" if False else "smoke_structured", out)

    def test_a_failing_provider_is_reported_without_the_key(self):
        client = FakeGeminiClient([HttpError(401, "bad key dummy-llm-key-not-real-0009")] * 2)
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            code, out = self.run_cli(["llm-smoke", "--authorize-live"], **self.ENV)
        self.assertEqual(code, CLI.EXIT_PROVIDER)
        self.assertNotIn("dummy-llm-key", out)
        self.assertIn("LLM_PROVIDER_ERROR", out)

    def test_the_request_cap_of_two_holds_even_with_retries(self):
        client = FakeGeminiClient([HttpError(503)] * 10)
        with mock.patch.object(RC, "CLIENT_FACTORY", lambda c: client):
            self.run_cli(["llm-smoke", "--authorize-live"], **dict(self.ENV, LLM_MAX_RETRIES="5"))
        self.assertLessEqual(len(client.requests), 2)

    def test_a_missing_sdk_is_a_clean_error_not_a_traceback(self):
        from adi.tests.support import without_module
        with without_module("google.genai"), without_module("google"):
            code, out = self.run_cli(["llm-smoke", "--authorize-live"], **self.ENV)
        self.assertEqual(code, CLI.EXIT_PROVIDER)
        self.assertIn("LLM_SDK_MISSING", out)


if __name__ == "__main__":
    unittest.main()
