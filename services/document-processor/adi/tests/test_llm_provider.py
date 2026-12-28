"""Gemini adapter behaviour with a fake client: request shape, structured output, function calling, usage, retries, budget, error classes. No network."""
import json
import unittest

from adi import config as C
from adi.llm import CallBudget, GeminiAdapter, LLMError, LLMRequest, ToolDeclaration, request_config, usage_from
from adi.security_contract import ALLOW, SecurityVerdict
from adi.tests.support import FakeGeminiClient, HttpError, NoNetworkTestCase

KEY = "dummy-llm-key-not-real-0004"


class Allow:
    name = "test-allow"

    def inspect(self, request):
        return SecurityVerdict(ALLOW, self.name)


def cfg(**over):
    env = {"LLM_ENABLED": "true", "LLM_API_KEY": KEY, "LLM_MODEL": "test-model-name", "LLM_MAX_RETRIES": "2", "LLM_MAX_CALLS_PER_WORKFLOW": "5"}
    env.update(over)
    return C.load_config(env).llm


def adapter(client, **over):
    sleeps = over.pop("sleeps", [])
    return GeminiAdapter(cfg(**over), gate=Allow(), client_factory=lambda c: client, sleep=sleeps.append)


SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
TOOL = ToolDeclaration("check_thing", "Checks a thing", {"type": "object", "properties": {"finding_ref": {"type": "string"}}, "required": ["finding_ref"]})


class StructuredAndToolTests(NoNetworkTestCase):
    def test_structured_request_shape_and_parsed_answer(self):
        client = FakeGeminiClient(['{"ok": true}'])
        r = adapter(client, LLM_TEMPERATURE="0.2", LLM_MAX_OUTPUT_TOKENS="300").generate(LLMRequest("t", "hello", {"task": "x"}, system="be careful", response_schema=SCHEMA))
        self.assertEqual(r.parsed, {"ok": True})
        sent = client.requests[0]
        self.assertEqual(sent["model"], "test-model-name")
        self.assertIn('{"task":"x"}', sent["contents"])
        self.assertEqual(sent["config"]["response_mime_type"], "application/json")
        self.assertEqual(sent["config"]["response_json_schema"], SCHEMA)
        self.assertEqual((sent["config"]["temperature"], sent["config"]["max_output_tokens"], sent["config"]["system_instruction"]), (0.2, 300, "be careful"))
        self.assertNotIn(KEY, json.dumps(sent, default=str))

    def test_malformed_structured_answers_are_refused(self):
        for text in ("not json", "[1, 2]", ""):
            with self.assertRaises(LLMError) as ctx:
                adapter(FakeGeminiClient([text])).generate(LLMRequest("t", "hello", response_schema=SCHEMA))
            self.assertEqual(ctx.exception.code, "LLM_BAD_RESPONSE")

    def test_oversized_answers_are_refused(self):
        with self.assertRaises(LLMError) as ctx:
            adapter(FakeGeminiClient(["x" * 25000])).generate(LLMRequest("t", "hello"))
        self.assertEqual(ctx.exception.code, "LLM_BAD_RESPONSE")

    def test_function_calling_returns_requests_and_never_executes_them(self):
        client = FakeGeminiClient([{"text": None, "calls": [("check_thing", {"finding_ref": "FND-001"})]}])
        r = adapter(client).generate(LLMRequest("t", "which tool?", tools=(TOOL,)))
        self.assertEqual([(c.name, c.arguments) for c in r.tool_calls], [("check_thing", {"finding_ref": "FND-001"})])
        c = client.requests[0]["config"]
        self.assertEqual(c["automatic_function_calling"], {"disable": True})
        self.assertEqual(c["tool_config"]["function_calling_config"]["allowed_function_names"], ["check_thing"])
        self.assertEqual(c["tools"][0]["function_declarations"][0]["parameters_json_schema"], TOOL.parameters)

    def test_a_missing_tool_request_is_a_bad_response_when_one_is_required(self):
        with self.assertRaises(LLMError) as ctx:
            adapter(FakeGeminiClient(["I would rather chat"])).generate(LLMRequest("t", "which tool?", tools=(TOOL,)))
        self.assertEqual(ctx.exception.code, "LLM_BAD_RESPONSE")
        r = adapter(FakeGeminiClient(["no tool needed"])).generate(LLMRequest("t", "which tool?", tools=(TOOL,), tool_mode="AUTO"))
        self.assertEqual((r.text, r.tool_calls), ("no tool needed", ()))

    def test_request_config_is_plain_dicts_the_sdk_accepts(self):
        try:
            from google.genai import types
        except ImportError:
            self.skipTest("google-genai SDK not installed in this environment")
        c = request_config(LLMRequest("t", "p", system="s", response_schema=SCHEMA, tools=(TOOL,)), cfg())
        types.GenerateContentConfig(**c)


class UsageAndCostTests(NoNetworkTestCase):
    def test_usage_is_captured_and_accumulated(self):
        ad = adapter(FakeGeminiClient([{"text": "{}", "usage": (100, 40, 140)}, {"text": "{}", "usage": (10, 5, 15)}]))
        r1 = ad.generate(LLMRequest("t", "a"))
        ad.generate(LLMRequest("t", "b"))
        self.assertEqual((r1.usage.input_tokens, r1.usage.output_tokens), (100, 40))
        self.assertEqual((ad.usage.input_tokens, ad.usage.output_tokens, ad.usage.total_tokens), (110, 45, 155))
        self.assertIsNone(ad.usage.estimated_cost)                      # no price configured: no estimate, never a guess

    def test_cost_is_an_estimate_from_configured_prices_only(self):
        ad = adapter(FakeGeminiClient([{"text": "{}", "usage": (1000000, 500000, 1500000)}]), LLM_INPUT_COST_PER_MTOK="0.5", LLM_OUTPUT_COST_PER_MTOK="2")
        self.assertEqual(str(ad.generate(LLMRequest("t", "a")).usage.estimated_cost), "1.5")

    def test_missing_usage_metadata_is_reported_as_unknown(self):
        r = adapter(FakeGeminiClient([{"text": "{}", "usage": None}])).generate(LLMRequest("t", "a"))
        self.assertIsNone(r.usage.input_tokens)
        self.assertEqual(usage_from(object(), cfg()).as_dict()["total_tokens"], None)


class ErrorAndBudgetTests(NoNetworkTestCase):
    def test_rate_limit_is_retried_with_backoff_then_reported_as_rate_limited(self):
        sleeps = []
        client = FakeGeminiClient([HttpError(429)] * 3)
        with self.assertRaises(LLMError) as ctx:
            adapter(client, sleeps=sleeps).generate(LLMRequest("t", "a"))
        self.assertEqual(ctx.exception.code, "LLM_RATE_LIMITED")
        self.assertEqual((len(client.requests), sleeps), (3, [2, 4]))

    def test_timeout_and_unavailable_have_their_own_codes(self):
        for exc, code in ((TimeoutError("slow"), "LLM_TIMEOUT"), (HttpError(503), "LLM_UNAVAILABLE"), (ConnectionError("down"), "LLM_UNAVAILABLE")):
            with self.assertRaises(LLMError) as ctx:
                adapter(FakeGeminiClient([exc] * 3)).generate(LLMRequest("t", "a"))
            self.assertEqual(ctx.exception.code, code)

    def test_a_permanent_error_is_not_retried_and_is_sanitised(self):
        client = FakeGeminiClient([HttpError(400, "bad request for key %s from whatsapp:+96550000001" % KEY)])
        with self.assertRaises(LLMError) as ctx:
            adapter(client).generate(LLMRequest("t", "a"))
        self.assertEqual((ctx.exception.code, len(client.requests)), ("LLM_PROVIDER_ERROR", 1))
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertNotIn("96550000001", str(ctx.exception))

    def test_the_per_workflow_budget_counts_retries_and_cannot_be_exceeded(self):
        client = FakeGeminiClient([HttpError(503), "{}", "{}", "{}", "{}"])
        ad = adapter(client, LLM_MAX_CALLS_PER_WORKFLOW="3")
        ad.generate(LLMRequest("t", "a"))                          # 1 failed + 1 ok = 2 requests
        ad.generate(LLMRequest("t", "b"))                          # 3rd
        with self.assertRaises(LLMError) as ctx:
            ad.generate(LLMRequest("t", "c"))
        self.assertEqual(ctx.exception.code, "LLM_BUDGET_EXHAUSTED")
        self.assertEqual(len(client.requests), 3)

    def test_retries_stop_when_the_budget_is_nearly_used(self):
        client = FakeGeminiClient([HttpError(503)] * 5)
        with self.assertRaises(LLMError):
            adapter(client, LLM_MAX_CALLS_PER_WORKFLOW="2", LLM_MAX_RETRIES="5").generate(LLMRequest("t", "a"))
        self.assertEqual(len(client.requests), 2)

    def test_a_guard_refusal_happens_before_any_request(self):
        client = FakeGeminiClient(["{}"])
        from adi.privacy import OutboundViolation

        def guard(text):
            raise OutboundViolation(["CANARY"])
        ad = GeminiAdapter(cfg(), gate=Allow(), client_factory=lambda c: client, guards=(guard,))
        with self.assertRaises(LLMError) as ctx:
            ad.generate(LLMRequest("t", "a"))
        self.assertEqual((ctx.exception.code, client.requests), ("LLM_OUTBOUND_REFUSED", []))

    def test_budget_object(self):
        b = CallBudget(1)
        b.reserve()
        with self.assertRaises(LLMError):
            b.reserve()


if __name__ == "__main__":
    unittest.main()
