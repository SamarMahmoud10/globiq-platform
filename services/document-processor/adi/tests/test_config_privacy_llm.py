import json
import sys
import unittest
from pathlib import Path

from adi import config as C
from adi import privacy as P
from adi.llm import DisabledLLM, GeminiAdapter, LLMDisabledError, LLMError, LLMRequest, build_llm
from adi.secret_values import Secret, scrub
from adi.security_contract import ALLOW, SENTINELX_STATUS, GateRequest, SecurityVerdict, UnavailableGate
from adi.tests.support import FAKE_SID, FAKE_TOKEN, NoNetworkTestCase, TO


class ConfigTests(NoNetworkTestCase):
    def test_every_default_is_the_safe_one(self):
        cfg = C.load_config({})
        self.assertFalse(cfg.llm.enabled)
        self.assertEqual(cfg.llm.model, "")                       # no model identifier is hardcoded
        self.assertFalse(cfg.notifications.enabled)
        self.assertTrue(cfg.notifications.dry_run)
        self.assertTrue(cfg.notifications.require_approval)
        self.assertEqual(cfg.notifications.provider, "dry_run")

    def test_secrets_never_appear_in_repr_str_or_redacted_view(self):
        cfg = self.config(LLM_API_KEY="dummy-llm-key-not-real-0002")
        for text in (repr(cfg), str(cfg), json.dumps(cfg.redacted())):
            for secret in (FAKE_SID, FAKE_TOKEN, "dummy-llm-key-not-real-0002", "50000001"):
                self.assertNotIn(secret, text)
        self.assertEqual(cfg.redacted()["notifications"]["twilio_auth_token"], "set")

    def test_invalid_values_are_rejected_without_echoing_them(self):
        for bad in ({"NOTIFICATIONS_ENABLED": "maybe"}, {"LLM_PROVIDER": "other"}, {"NOTIFICATION_PROVIDER": "sms"}, {"LLM_TIMEOUT_SECONDS": "0"}, {"LLM_MAX_RETRIES": "99"},
                    {"TWILIO_WHATSAPP_TO": "0100"}):
            with self.assertRaises(C.ConfigError):
                C.load_config(bad)

    def test_numbers_are_normalised(self):
        self.assertEqual(C.normalize_whatsapp("+965 5000 0001"), "whatsapp:+96550000001")
        self.assertEqual(C.normalize_whatsapp("whatsapp:+96550000001"), TO)

    def test_env_file_accepts_known_keys_only(self):
        p = Path(self.state) / "adi.env"
        p.write_text("# c\nNOTIFICATIONS_ENABLED=true\nTWILIO_WHATSAPP_TO='%s'\n" % TO, encoding="utf-8")
        self.assertEqual(C.parse_env_file(p)["TWILIO_WHATSAPP_TO"], TO)
        p.write_text("SOMETHING_ELSE=1\n", encoding="utf-8")
        with self.assertRaises(C.ConfigError):
            C.parse_env_file(p)

    def test_env_example_is_complete_safe_and_holds_no_credentials(self):
        example = Path(__file__).resolve().parents[2] / ".env.example"
        values = C.parse_env_file(example)
        self.assertEqual(set(values) | {"GLOBIQ_ADI_STATE_DIR"}, set(C.KNOWN_KEYS))              # every setting is documented
        for secret_key in ("LLM_API_KEY", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_TO", "LLM_MODEL"):
            self.assertEqual(values[secret_key], "", secret_key)
        cfg = C.load_config(values)
        self.assertEqual((cfg.llm.enabled, cfg.notifications.enabled, cfg.notifications.dry_run, cfg.notifications.require_approval), (False, False, True, True))

    def test_state_dir_defaults_outside_the_repository(self):
        repo = Path(__file__).resolve().parents[4]
        self.assertNotIn(repo, C.default_state_dir({"LOCALAPPDATA": str(self.state)}).parents)


class SecretTests(unittest.TestCase):
    def test_secret_wrapper(self):
        s = Secret("abc123")
        self.assertNotIn("abc123", repr(s) + str(s) + "%s" % s + json.dumps({"k": repr(s)}))
        self.assertEqual(s.reveal(), "abc123")
        with self.assertRaises(AttributeError):
            s._value = "x"

    def test_scrub_removes_credentials_numbers_and_ids(self):
        raw = "Auth failed for %s with token %s sending to whatsapp:+96550000001 / +201000000000 key AIza%s" % (FAKE_SID, FAKE_TOKEN, "a" * 30)
        out = scrub(raw, [FAKE_TOKEN])
        for leaked in (FAKE_TOKEN, "96550000001", "201000000000", "AIza"):
            self.assertNotIn(leaked, out)


class PrivacyTests(unittest.TestCase):
    def codes(self, payload, channel=P.CHANNEL_NOTIFICATION):
        return P.violations(payload, channel)

    def test_clean_report_text_passes(self):
        P.validate_outbound("*Items*: 97 fully matched\n- PO amount: +52.000 (2)\nRef a4c3b0165d91", P.CHANNEL_NOTIFICATION)

    def test_each_forbidden_shape_is_refused(self):
        cases = {"FILE_PATH": r"see C:\Users\me\file", "EMAIL_ADDRESS": "mail a.b@corp.com", "PHONE_NUMBER": "call +201000000000", "CREDENTIAL_SHAPE": "sid " + FAKE_SID,
                 "ENCODED_BLOB": "A" * 220, "RAW_FILE_CONTENT": "%PDF-1.7 ...", "UNRESOLVED_PLACEHOLDER": "total {{total}}", "SOURCE_CELL_REFERENCE": "see Sheet1!B12",
                 "FILE_NAME": "from invoice_final.xlsx", "LONG_DIGIT_RUN": "account 1234567890123456", "TOO_LONG": "x" * 1001, "CONTROL_CHARACTER": "a\u202eb"}
        for code, text in cases.items():
            self.assertIn(code, self.codes(text), code)
        with self.assertRaises(P.OutboundViolation) as ctx:
            P.validate_outbound("sid " + FAKE_SID, P.CHANNEL_NOTIFICATION)
        self.assertNotIn(FAKE_SID, str(ctx.exception))                  # the refusal never repeats the payload

    def test_raw_bytes_are_never_allowed(self):
        self.assertIn("RAW_BYTES", self.codes(b"PK\x03\x04binary"))

    def test_amounts_with_separators_are_not_mistaken_for_account_numbers(self):
        self.assertEqual(self.codes("Total 1,234,567.890 KWD and 52.000 and 3384.60"), [])

    def test_llm_channel_is_allowlist_only(self):
        self.assertEqual(self.codes({"task": "x", "counts": {"status": 1}}, P.CHANNEL_LLM), [])
        self.assertIn("KEY_NOT_ALLOWLISTED", self.codes({"task": "x", "item_description": "Secret product"}, P.CHANNEL_LLM))
        self.assertIn("STRUCTURED_PAYLOAD_NOT_ALLOWED", self.codes({"a": 1}, P.CHANNEL_NOTIFICATION))
        self.assertIn("UNKNOWN_CHANNEL", self.codes("x", "carrier-pigeon"))

    def test_minimize_drops_everything_not_allowlisted(self):
        out = P.minimize({"counts": {"n": 1, "company": "ACME"}, "company": "ACME", "list": [{"task": "t", "path": "C:\\x"}]}, {"counts", "n", "task", "list"})
        self.assertEqual(out, {"counts": {"n": 1}, "list": [{"task": "t"}]})

    def test_redaction(self):
        out = P.redact_text("mail x@y.com phone +201000000000 id %s path C:\\data\\f.xlsx" % FAKE_SID)
        for leaked in ("x@y.com", "201000000000", FAKE_SID, "C:\\data"):
            self.assertNotIn(leaked, out)

    def test_opaque_references_are_stable_and_reversible_only_locally(self):
        refs = P.OpaqueRefs()
        a, b = refs.ref("item", "REG-0001"), refs.ref("item", "REG-0002")
        self.assertEqual((a, refs.ref("item", "REG-0001")), ("ITEM-001", "ITEM-001"))
        self.assertNotEqual(a, b)
        self.assertEqual(refs.resolve(a), "REG-0001")
        self.assertNotIn("REG-0001", a)

    def test_placeholder_assembly_is_strict(self):
        self.assertEqual(P.assemble("A {{x}} B {{y}}", {"x": 1, "y": "z"}), "A 1 B z")
        for tpl, vals in (("{{x}}", {}), ("{{x}}", {"x": 1, "extra": 2})):
            with self.assertRaises(ValueError):
                P.assemble(tpl, vals)

    def test_a_cell_value_cannot_inject_a_placeholder(self):
        self.assertNotIn("{{", P.single_line("{{total}} \u202e evil\n\nline"))


class AllowGate:
    name = "test-allow"

    def inspect(self, request):
        return SecurityVerdict(ALLOW, self.name)


class FakeGenAIClient:
    def __init__(self, plan):
        self.plan, self.calls = list(plan), []
        outer = self

        class Models:
            def generate_content(self, model, contents, config=None):
                outer.calls.append((model, contents))
                item = outer.plan.pop(0)
                if isinstance(item, Exception):
                    raise item
                return type("R", (), {"text": item})()
        self.models = Models()


class TransientError(Exception):
    code = 503


class LLMTests(NoNetworkTestCase):
    def test_disabled_by_default_and_never_imports_the_sdk(self):
        sys.modules.pop("google.genai", None)
        llm = build_llm(C.load_config({}).llm)
        self.assertIsInstance(llm, DisabledLLM)
        with self.assertRaises(LLMDisabledError):
            llm.generate(LLMRequest("t", "p"))
        self.assertNotIn("google.genai", sys.modules)

    def cfg(self, **over):
        return C.load_config({"LLM_ENABLED": "true", "LLM_API_KEY": "dummy-llm-key-not-real-0002", "LLM_MODEL": "test-model-name", "LLM_MAX_RETRIES": "2", **over}).llm

    def test_enabled_but_unconfigured_is_refused(self):
        for over, code in (({"LLM_API_KEY": ""}, "LLM_NO_API_KEY"), ({"LLM_MODEL": ""}, "LLM_NO_MODEL")):
            with self.assertRaises(LLMError) as ctx:
                GeminiAdapter(self.cfg(**over), gate=AllowGate(), client_factory=lambda c: FakeGenAIClient(["x"])).generate(LLMRequest("t", "hello"))
            self.assertEqual(ctx.exception.code, code)

    def test_without_security_clearance_nothing_is_sent(self):
        client = FakeGenAIClient(["never"])
        with self.assertRaises(LLMError) as ctx:
            GeminiAdapter(self.cfg(), client_factory=lambda c: client).generate(LLMRequest("t", "hello"))     # default gate: SentinelX unavailable
        self.assertEqual(ctx.exception.code, "LLM_SECURITY_GATE_UNAVAILABLE")
        self.assertEqual(client.calls, [])

    def test_privacy_boundary_stops_confidential_payloads_before_the_client(self):
        client = FakeGenAIClient(["never"])
        ad = GeminiAdapter(self.cfg(), gate=AllowGate(), client_factory=lambda c: client)
        for req in (LLMRequest("t", r"summarise C:\data\POW-2526.xlsx"), LLMRequest("t", "ok", {"item_description": "Secret"}), LLMRequest("t", "mail a@b.co")):
            with self.assertRaises(LLMError) as ctx:
                ad.generate(req)
            self.assertEqual(ctx.exception.code, "LLM_OUTBOUND_REFUSED")
        self.assertEqual(client.calls, [])

    def test_allowed_call_uses_the_configured_model_and_retries_only_transient_errors(self):
        client = FakeGenAIClient([TransientError("busy"), "answer"])
        slept = []
        ad = GeminiAdapter(self.cfg(), gate=AllowGate(), client_factory=lambda c: client, sleep=slept.append)
        out = ad.generate(LLMRequest("t", "hello", {"task": "x"}))
        self.assertEqual((out.text, out.model), ("answer", "test-model-name"))
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(len(slept), 1)
        fatal = FakeGenAIClient([ValueError("bad request")])
        with self.assertRaises(LLMError):
            GeminiAdapter(self.cfg(), gate=AllowGate(), client_factory=lambda c: fatal, sleep=slept.append).generate(LLMRequest("t", "hello"))
        self.assertEqual(len(fatal.calls), 1)

    def test_provider_errors_do_not_leak_the_key(self):
        client = FakeGenAIClient([ValueError("bad key dummy-llm-key-not-real-0002")])
        with self.assertRaises(LLMError) as ctx:
            GeminiAdapter(self.cfg(), gate=AllowGate(), client_factory=lambda c: client).generate(LLMRequest("t", "hello"))
        self.assertNotIn("dummy-llm-key-not-real-0002", str(ctx.exception))


class SentinelContractTests(unittest.TestCase):
    def test_the_contract_does_not_claim_capabilities_that_do_not_exist(self):
        self.assertFalse(SENTINELX_STATUS["executable_component_found"])
        self.assertEqual(SENTINELX_STATUS["supported_capabilities"], [])
        v = UnavailableGate().inspect(GateRequest("to_llm", "llm", "text"))
        self.assertEqual(v.decision, "unavailable")


if __name__ == "__main__":
    unittest.main()


class Adi03ConfigTests(NoNetworkTestCase):
    def test_new_settings_default_to_the_safe_values(self):
        cfg = C.load_config({})
        self.assertFalse(cfg.reflection.enabled)
        self.assertEqual((cfg.reflection.max_iterations, cfg.llm.max_calls_per_workflow, cfg.llm.max_output_tokens, cfg.llm.temperature), (2, 12, 1024, 0.0))
        self.assertEqual(C.execution_mode(cfg).letter, "A")

    def test_all_required_settings_are_read(self):
        cfg = C.load_config({"LLM_ENABLED": "true", "LLM_TEMPERATURE": "0.4", "LLM_MAX_OUTPUT_TOKENS": "500", "LLM_MAX_CALLS_PER_WORKFLOW": "6", "REFLECTION_ENABLED": "true",
                             "MAX_REFLECTION_ITERATIONS": "3"})
        self.assertEqual((cfg.llm.temperature, cfg.llm.max_output_tokens, cfg.llm.max_calls_per_workflow, cfg.reflection.max_iterations), (0.4, 500, 6, 3))

    def test_each_execution_mode_follows_two_independent_switches(self):
        cases = [({}, "A"), ({"NOTIFICATIONS_ENABLED": "true"}, "B"), ({"LLM_ENABLED": "true", "REFLECTION_ENABLED": "true"}, "C"),
                 ({"LLM_ENABLED": "true", "REFLECTION_ENABLED": "true", "NOTIFICATIONS_ENABLED": "true"}, "D")]
        for env, letter in cases:
            self.assertEqual(C.execution_mode(C.load_config(env)).letter, letter, env)

    def test_incompatible_combinations_are_refused_without_echoing_values(self):
        for env in ({"REFLECTION_ENABLED": "true"}, {"LLM_ENABLED": "true", "REFLECTION_ENABLED": "true", "LLM_MAX_CALLS_PER_WORKFLOW": "3"},
                    {"MAX_REFLECTION_ITERATIONS": "0"}, {"MAX_REFLECTION_ITERATIONS": "9"}, {"LLM_TEMPERATURE": "5"}, {"LLM_MAX_OUTPUT_TOKENS": "1"}):
            with self.assertRaises(C.ConfigError):
                C.load_config(env)

    def test_reflection_problems_list_what_is_missing(self):
        cfg = C.load_config({"LLM_ENABLED": "true", "REFLECTION_ENABLED": "true"})
        self.assertEqual({c for c, _ in C.reflection_problems(cfg)}, {"LLM_NO_API_KEY", "LLM_NO_MODEL"})
        self.assertEqual({c for c, _ in C.reflection_problems(C.load_config({}))}, {"LLM_DISABLED", "REFLECTION_DISABLED"})

    def test_redacted_view_reports_the_mode_and_hides_the_key(self):
        view = C.load_config({"LLM_API_KEY": "dummy-llm-key-not-real-0003"}).redacted()
        self.assertEqual(view["execution_mode"][0], "A")
        self.assertNotIn("dummy-llm-key", json.dumps(view))
