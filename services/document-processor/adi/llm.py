"""Provider-independent LLM adapter (ADI-01 foundation). NOTHING in ADI-01/02 calls it: it exists so ADI-03 can plug in without touching the notification or report code.

Guarantees by construction:
  * `build_llm` returns `DisabledLLM` unless LLM_ENABLED is true; `DisabledLLM.generate` always raises.
  * `GeminiAdapter` refuses to run without an API key AND an explicit model name (no model is hardcoded), without a security-gate ALLOW, or with a payload the privacy boundary refuses.
  * The google-genai SDK is imported only inside a real call, so the application runs without it and without a key.
  * Tests inject a fake client; no automated test makes a network call.
"""
import hashlib
import time
from dataclasses import dataclass, field
from typing import Protocol

from .privacy import CHANNEL_LLM, OutboundViolation, validate_outbound
from .secret_values import scrub
from .security_contract import DIRECTION_TO_LLM, GateRequest, SecurityBlocked, UnavailableGate, require_allow


class LLMError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class LLMDisabledError(LLMError):
    def __init__(self):
        super().__init__("LLM_DISABLED", "the LLM is disabled (LLM_ENABLED is not true)")


@dataclass(frozen=True)
class LLMRequest:
    task: str
    prompt: str = field(repr=False)
    payload: dict = field(default_factory=dict, repr=False)      # structured, allowlisted facts only
    language: str = "en"


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    provider: str


class LLMAdapter(Protocol):
    name: str

    def generate(self, request: LLMRequest) -> LLMResponse: ...


class DisabledLLM:
    name = "disabled"

    def generate(self, request):
        raise LLMDisabledError()


def _transient(exc):
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return isinstance(exc, (TimeoutError, ConnectionError)) or code in (408, 429, 500, 502, 503, 504)


class GeminiAdapter:
    name = "gemini"

    def __init__(self, config, gate=None, client_factory=None, sleep=time.sleep):
        self.config, self.gate, self._client_factory, self._sleep, self._client = config, gate or UnavailableGate(), client_factory, sleep, None

    def _client_obj(self):
        if self._client is None:
            if self._client_factory:
                self._client = self._client_factory(self.config)
            else:
                from google import genai                   # official google-genai SDK, imported lazily
                from google.genai import types
                self._client = genai.Client(api_key=self.config.api_key.reveal(), http_options=types.HttpOptions(timeout=int(self.config.timeout_seconds * 1000)))
        return self._client

    def generate(self, request):
        c = self.config
        if not c.enabled:
            raise LLMDisabledError()
        if not c.api_key:
            raise LLMError("LLM_NO_API_KEY", "LLM_API_KEY is not set")
        if not c.model:
            raise LLMError("LLM_NO_MODEL", "LLM_MODEL is not set; no model is chosen by default")
        try:
            validate_outbound(request.prompt, CHANNEL_LLM)
            if request.payload:
                validate_outbound(request.payload, CHANNEL_LLM)
        except OutboundViolation as v:
            raise LLMError("LLM_OUTBOUND_REFUSED", str(v))
        try:
            require_allow(self.gate, GateRequest(DIRECTION_TO_LLM, CHANNEL_LLM, request.prompt, hashlib.sha256(request.prompt.encode("utf-8")).hexdigest(), request.task))
        except SecurityBlocked as b:
            raise LLMError("LLM_SECURITY_GATE_" + b.verdict.decision.upper(), str(b))
        client, attempt = self._client_obj(), 0
        while True:
            try:
                out = client.models.generate_content(model=c.model, contents=request.prompt)
                return LLMResponse(getattr(out, "text", "") or "", c.model, self.name)
            except Exception as exc:                                  # SDK error types vary; classification is by status code
                if attempt < c.max_retries and _transient(exc):
                    attempt += 1
                    self._sleep(min(2 ** attempt, 8))
                    continue
                raise LLMError("LLM_PROVIDER_ERROR", scrub(str(exc), [c.api_key])[:300])


def build_llm(config, gate=None, client_factory=None):
    if not config.enabled:
        return DisabledLLM()
    if config.provider == "gemini":
        return GeminiAdapter(config, gate=gate, client_factory=client_factory)
    raise LLMError("LLM_UNKNOWN_PROVIDER", "unsupported provider")
