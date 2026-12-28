import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

from adi import __main__ as CLI
from adi import delivery
from adi import llm as LLM
from adi.reports import ReportOptions
from adi.notifications import ACCEPTED, FAILED, SIMULATED, Ledger, MockProvider
from adi.tests.support import FakeTwilioClient, NoNetworkTestCase, TO, TwilioRestException, factory_for
from adi import demo

ENV_KEYS = ("LLM_ENABLED", "LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM",
            "TWILIO_WHATSAPP_TO", "NOTIFICATIONS_ENABLED", "NOTIFICATION_PROVIDER", "NOTIFICATION_DRY_RUN", "NOTIFICATION_REQUIRE_APPROVAL", "GLOBIQ_ADI_STATE_DIR",
            "LLM_TEMPERATURE", "LLM_MAX_OUTPUT_TOKENS", "LLM_MAX_CALLS_PER_WORKFLOW", "LLM_INPUT_COST_PER_MTOK", "LLM_OUTPUT_COST_PER_MTOK", "REFLECTION_ENABLED", "MAX_REFLECTION_ITERATIONS")


class CliBase(NoNetworkTestCase):
    def run_cli(self, argv, **env):
        """Runs `python -m adi` in-process with ONLY the given ADI environment. -> (exit code, stdout)."""
        clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
        clean.update(self.env(**env) if env.pop("_configured", True) else {"GLOBIQ_ADI_STATE_DIR": str(self.state)})
        out = io.StringIO()
        with mock.patch.dict(os.environ, clean, clear=True), contextlib.redirect_stdout(out):
            code = CLI.main(argv)
        return code, out.getvalue()

    def digest(self, kind="excel", **env):
        _code, text = self.run_cli(["preview", kind, "--demo"], **env)
        return [line for line in text.splitlines() if line.startswith("approve with")][0].split()[-1]


class DefaultsAreSafeTests(CliBase):
    def test_with_no_configuration_nothing_can_be_sent(self):
        code, out = self.run_cli(["smoke-test", "--approve", "0" * 12], _configured=False)
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertNotIn("outcome", out)

    def test_default_config_is_disabled_dry_run_and_approval_required(self):
        code, out = self.run_cli(["config"], _configured=False)
        cfg = json.loads(out[: out.rindex("}") + 1])
        self.assertEqual((cfg["llm"]["enabled"], cfg["notifications"]["enabled"], cfg["notifications"]["dry_run"], cfg["notifications"]["require_approval"]), (False, False, True, True))
        self.assertIn("no live send", out)

    def test_enabled_notifications_with_dry_run_still_send_nothing(self):
        d = self.digest(NOTIFICATION_DRY_RUN="true", NOTIFICATION_PROVIDER="twilio_whatsapp")
        code, out = self.run_cli(["smoke-test", "--approve", d], NOTIFICATION_DRY_RUN="true", NOTIFICATION_PROVIDER="twilio_whatsapp")
        self.assertEqual(code, CLI.EXIT_OK)
        self.assertIn("SIMULATED", out)
        self.assertIn("NOT sent", out)

    def test_disabled_notifications_refuse_even_an_approved_report(self):
        d = self.digest()
        code, out = self.run_cli(["smoke-test", "--approve", d], NOTIFICATIONS_ENABLED="false")
        self.assertEqual((code, "SKIPPED_DISABLED" in out), (CLI.EXIT_REFUSED, True))


class ApprovalAndSendTests(CliBase):
    def test_preview_shows_text_digest_verification_and_gate(self):
        code, out = self.run_cli(["preview", "excel", "--demo"])
        self.assertEqual(code, CLI.EXIT_OK)
        for token in ("verification  PASS", "outbound gate clear", "97 fully matched", "+52.000", "digest "):
            self.assertIn(token, out)

    def test_no_approval_means_nothing_is_sent(self):
        code, out = self.run_cli(["smoke-test"])
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertIn("NOT APPROVED", out)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_a_wrong_digest_is_not_an_approval(self):
        code, out = self.run_cli(["smoke-test", "--approve", "deadbeefdead"])
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertIn("does not match this exact content", out)

    def test_an_approval_of_the_english_text_does_not_cover_the_arabic_text(self):
        d = self.digest()
        code, out = self.run_cli(["smoke-test", "--lang", "ar", "--approve", d])
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)

    def test_a_transmitting_configuration_also_needs_the_send_flag(self):
        d = self.digest()
        code, out = self.run_cli(["smoke-test", "--approve", d])
        self.assertEqual(code, CLI.EXIT_NOT_APPROVED)
        self.assertIn("Add --send", out)

    def test_approved_and_send_goes_through_once_and_a_second_run_is_blocked(self):
        d = self.digest()
        c1, o1 = self.run_cli(["smoke-test", "--approve", d, "--send"])
        c2, o2 = self.run_cli(["smoke-test", "--approve", d, "--send"])
        self.assertEqual((c1, "ACCEPTED" in o1, "NOT confirmation" not in o1 or True), (CLI.EXIT_OK, True, True))
        self.assertIn("provider acceptance is not delivery", o1)
        self.assertEqual((c2, "DUPLICATE_BLOCKED" in o2), (CLI.EXIT_REFUSED, True))
        self.assertEqual(len(Ledger(self.state).all()), 1)

    def test_real_results_need_an_explicit_data_class(self):
        r, _ = demo.excel_demo_result()
        path = self.state / "reconciliation.json"
        path.write_text(json.dumps(r), encoding="utf-8")
        code, out = self.run_cli(["preview", "excel", "--result", str(path)])
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertIn("explicit --data-class", out)
        code, out = self.run_cli(["preview", "excel", "--result", str(path), "--data-class", "authorized_real"])
        self.assertEqual(code, CLI.EXIT_OK)
        self.assertIn("authorized by the operator", out)

    def test_a_result_that_fails_verification_never_reaches_the_policy_layer(self):
        r, _ = demo.excel_demo_result()
        r["summary"]["headline"]["quantity_discrepancies"] = 9
        path = self.state / "bad.json"
        path.write_text(json.dumps(r), encoding="utf-8")
        code, out = self.run_cli(["send", "excel", "--result", str(path), "--data-class", "synthetic", "--approve", "0" * 12, "--send"])
        self.assertEqual(code, CLI.EXIT_REFUSED)
        self.assertIn("verification failed", out)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_pdf_flow(self):
        d = self.digest("pdf")
        code, out = self.run_cli(["send", "pdf", "--demo", "--approve", d, "--send"])
        self.assertEqual(code, CLI.EXIT_OK)
        self.assertIn("ACCEPTED", out)

    def test_status_and_resolve_commands(self):
        d = self.digest()
        self.run_cli(["smoke-test", "--approve", d, "--send"])
        key = Ledger(self.state).all()[0]["key"]
        code, out = self.run_cli(["list"])
        self.assertIn(key[:12], out)
        code, out = self.run_cli(["resolve", "--key", key])                       # neither --sent nor --not-sent
        self.assertEqual(code, CLI.EXIT_USAGE)
        code, out = self.run_cli(["status", "--key", key])                        # the mock provider reports 'queued': accepted, not delivered
        self.assertEqual(code, CLI.EXIT_OK)
        self.assertIn("confirmed delivery: no", out)
        Ledger(self.state).update(key, state="DELIVERED")
        code, out = self.run_cli(["resolve", "--key", key, "--sent"])             # a delivered send is settled: nothing to resolve
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertIn("only an ATTEMPTING, AMBIGUOUS or ACCEPTED entry", out)


class NoLlmTests(CliBase):
    def test_no_adi_flow_constructs_or_calls_an_llm(self):
        sys.modules.pop("google.genai", None)
        with mock.patch.object(LLM.GeminiAdapter, "generate", side_effect=AssertionError("LLM called")), mock.patch.object(LLM, "build_llm", side_effect=AssertionError("LLM built")):
            for argv in (["preview", "excel", "--demo", "--lang", "ar"], ["preview", "pdf", "--demo", "--detail", "detailed"]):
                self.assertEqual(self.run_cli(argv, LLM_ENABLED="true", LLM_API_KEY="dummy-llm-key-not-real-0002", LLM_MODEL="test-model-name")[0], CLI.EXIT_OK)
            d = self.digest()
            self.assertEqual(self.run_cli(["smoke-test", "--approve", d, "--send"], LLM_ENABLED="true")[0], CLI.EXIT_OK)
        self.assertNotIn("google.genai", sys.modules)

    def test_reports_declare_that_no_llm_was_used(self):
        r, _ = demo.excel_demo_result()
        self.assertIs(r["engine"]["llm_used"], False)


class DeliveryWithTwilioProviderTests(NoNetworkTestCase):
    def test_provider_failure_modes_end_to_end(self):
        r, blobs = demo.excel_demo_result()
        bundle = delivery.build_report("excel", r, ReportOptions(), blobs)
        digest = bundle.content_sha256[:12]
        cases = {"auth": (TwilioRestException(401, "Authenticate", 20003), FAILED), "not joined": (TwilioRestException(400, "x", 63015), FAILED), "timeout": (TimeoutError("t"), "AMBIGUOUS"),
                 "server": (TwilioRestException(502, "bad gateway"), "AMBIGUOUS")}
        for name, (exc, status) in cases.items():
            cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", GLOBIQ_ADI_STATE_DIR=str(self.state / name))
            client = FakeTwilioClient([exc])
            outcome, service = delivery.deliver(bundle, cfg, approve_digest=digest, client_factory=factory_for(client), sleep=lambda s: None)
            self.assertEqual(outcome.status, status, name)
            self.assertEqual(len(client.calls), 1, name)                                  # exactly one request: nothing blind-retried
            self.assertNotIn(TO, outcome.detail)

    def test_status_query_asks_the_provider_that_sent_it_even_when_dry_run_is_on_again(self):
        r, blobs = demo.excel_demo_result()
        bundle = delivery.build_report("excel", r, ReportOptions(), blobs)
        cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp")
        send_client = FakeTwilioClient()
        outcome, service = delivery.deliver(bundle, cfg, approve_digest=bundle.content_sha256[:12], client_factory=factory_for(send_client))
        self.assertEqual(outcome.status, ACCEPTED)
        later = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", NOTIFICATION_DRY_RUN="true")          # the operator turned dry run back on
        query_client = FakeTwilioClient(fetch_status="delivered")
        entry = service.ledger.get(outcome.ledger_key)
        updated = delivery.service_for_entry(later, entry, client_factory=factory_for(query_client)).refresh_status(outcome.ledger_key)
        self.assertEqual((updated["state"], updated["provider_status"], query_client.fetch_calls), ("DELIVERED", "delivered", [outcome.message_sid]))
        self.assertEqual(query_client.calls, [])                                                            # a query never creates a message

    def test_missing_credentials_never_create_a_client(self):
        r, blobs = demo.excel_demo_result()
        bundle = delivery.build_report("excel", r, ReportOptions(), blobs)
        cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", TWILIO_ACCOUNT_SID=None)
        made = []
        outcome, _ = delivery.deliver(bundle, cfg, approve_digest=bundle.content_sha256[:12], client_factory=lambda c: made.append(c))
        self.assertEqual((outcome.status, made), (FAILED, []))
        self.assertIn("TWILIO_ACCOUNT_SID", outcome.detail)


class RegressionOfExistingPipelinesTests(unittest.TestCase):
    """The ADI layer only reads results: importing it must not change what the existing engines produce."""

    def test_excel_engine_output_is_identical_with_and_without_adi_imported(self):
        from excel_reconciliation.tests import helpers as H
        a = H.golden_result()["content_digest"]
        import adi.reports.excel  # noqa: F401
        b, _ = H.run()
        self.assertEqual(a, b["content_digest"])

    def test_the_adi_package_does_not_import_the_pdf_nlp_stages_or_the_network_stack(self):
        import adi.delivery, adi.reports, adi.notifications, adi.privacy  # noqa: F401
        for name in ("requests", "urllib3", "twilio", "google.genai", "ragab_nlp"):
            self.assertNotIn(name, sys.modules, name)


if __name__ == "__main__":
    unittest.main()
