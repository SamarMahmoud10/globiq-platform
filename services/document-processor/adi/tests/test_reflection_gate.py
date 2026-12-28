import json
import unittest

from adi.llm import GeminiAdapter, LLMError, LLMRequest, gate_digest
from adi.reflection.gate import CompositeGate, StructuralPolicyGate, build_gate
from adi.security_contract import ALLOW, BLOCK, DIRECTION_FROM_LLM, DIRECTION_TO_LLM, DIRECTION_TOOL_CALL, REVIEW, UNAVAILABLE, GateRequest, SecurityVerdict, UnavailableGate
from adi.tests.support import FakeGeminiClient, NoNetworkTestCase
from adi import config as C


def cfg():
    return C.load_config({"LLM_ENABLED": "true", "LLM_API_KEY": "dummy-llm-key-not-real-0005", "LLM_MODEL": "test-model-name"}).llm


class GateTests(NoNetworkTestCase):
    def test_a_request_the_renderer_did_not_build_is_blocked_before_any_call(self):
        gate, structural = build_gate()
        client = FakeGeminiClient(["{}"])
        ad = GeminiAdapter(cfg(), gate=gate, client_factory=lambda c: client)
        with self.assertRaises(LLMError) as e:
            ad.generate(LLMRequest("t", "hello"))
        self.assertEqual((e.exception.code, client.requests), ("LLM_SECURITY_GATE_BLOCK", []))

    def test_an_attested_request_is_allowed_and_sentinelx_is_recorded_as_unavailable(self):
        gate, structural = build_gate()
        req = LLMRequest("t", "hello", {"task": "x"}, system="be careful")
        structural.attest(gate_digest(req))
        client = FakeGeminiClient(['{"a": 1}'])
        GeminiAdapter(cfg(), gate=gate, client_factory=lambda c: client).generate(req)
        self.assertEqual(len(client.requests), 1)
        self.assertEqual(gate.status()["unavailable"], UNAVAILABLE)               # honest: SentinelX did not inspect this
        self.assertEqual(gate.status()["adi-structural-policy"], ALLOW)

    def test_the_attestation_is_bound_to_the_exact_text(self):
        gate, structural = build_gate()
        req = LLMRequest("t", "hello")
        structural.attest(gate_digest(req))
        client = FakeGeminiClient(["{}"])
        with self.assertRaises(LLMError):
            GeminiAdapter(cfg(), gate=gate, client_factory=lambda c: client).generate(LLMRequest("t", "hello!"))
        self.assertEqual(client.requests, [])

    def test_model_answers_must_be_bounded_json_without_credential_link_or_contact_shapes(self):
        g = StructuralPolicyGate()

        def verdict(text):
            return g.inspect(GateRequest(DIRECTION_FROM_LLM, "llm", text)).decision
        self.assertEqual(verdict(json.dumps({"verdict": "ACCEPT"})), ALLOW)
        for bad in ("not json", "[1]", json.dumps({"text": "see https://evil.example/x"}), json.dumps({"text": "mail a@b.co"}), json.dumps({"text": "AIza" + "a" * 30}),
                    json.dumps({"x": "C:\\secret\\file"}), "{" + '"a":"%s"' % ("x" * 25000) + "}"):
            self.assertEqual(verdict(bad), BLOCK, bad[:40])

    def test_tool_requests_are_allowed_only_for_known_tools(self):
        g = StructuralPolicyGate(["verify_evidence"])
        ok = g.inspect(GateRequest(DIRECTION_TOOL_CALL, "llm", "verify_evidence[('finding_ref', 'FND-001')]")).decision
        no = g.inspect(GateRequest(DIRECTION_TOOL_CALL, "llm", "send_whatsapp[]")).decision
        self.assertEqual((ok, no), (ALLOW, BLOCK))

    def test_composite_semantics(self):
        class Fixed:
            def __init__(self, d, name="f"):
                self.d, self.name = d, name

            def inspect(self, r):
                return SecurityVerdict(self.d, self.name, (self.d,))
        req = GateRequest(DIRECTION_TO_LLM, "llm", "x")
        for gates, expect in (([(Fixed(ALLOW), True), (Fixed(ALLOW), False)], ALLOW), ([(Fixed(UNAVAILABLE), False), (Fixed(ALLOW), True)], ALLOW),
                              ([(Fixed(UNAVAILABLE), True), (Fixed(ALLOW), True)], UNAVAILABLE), ([(Fixed(ALLOW), True), (Fixed(BLOCK), False)], BLOCK),
                              ([(Fixed(REVIEW), False), (Fixed(ALLOW), True)], REVIEW), ([(Fixed(UNAVAILABLE), True)], UNAVAILABLE)):
            self.assertEqual(CompositeGate(gates).inspect(req).decision, expect)

    def test_a_real_sentinelx_gate_would_be_consulted_and_could_block(self):
        class Sentinel:
            name = "sentinelx"

            def inspect(self, r):
                return SecurityVerdict(BLOCK, self.name, ("policy",))
        gate, structural = build_gate(sentinelx=Sentinel())
        req = LLMRequest("t", "hello")
        structural.attest(gate_digest(req))
        client = FakeGeminiClient(["{}"])
        with self.assertRaises(LLMError) as e:
            GeminiAdapter(cfg(), gate=gate, client_factory=lambda c: client).generate(req)
        self.assertEqual((e.exception.code, client.requests), ("LLM_SECURITY_GATE_BLOCK", []))


if __name__ == "__main__":
    unittest.main()
