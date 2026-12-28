"""Provider-independent LLM adapter. ADI-03 uses it for bounded report reflection; ADI-01/02 commands never reach it.

Guarantees by construction:
  * `build_llm` returns `DisabledLLM` unless LLM_ENABLED is true; `DisabledLLM.generate` always raises.
  * `GeminiAdapter` refuses to run without an API key AND an explicit model name (no model is hardcoded), without a security-gate ALLOW, with a payload the privacy boundary
    refuses, or when an outbound guard (for example the confidential-value vault) objects. Every refusal happens BEFORE any request is built for the provider.
  * Every provider request, retries included, is counted against LLM_MAX_CALLS_PER_WORKFLOW; the budget cannot be exceeded.
  * Errors are classified (timeout, rate limit, unavailable, bad response, provider) and sanitised: no key, prompt or payload ever appears in an exception message.
  * Structured responses: the caller gives a JSON schema; the adapter returns parsed JSON or raises LLM_BAD_RESPONSE. Function calling: the caller declares tools; the adapter
    returns the model's REQUESTS as data and never executes anything (automatic function calling is switched off).
  * The google-genai SDK is imported only when a real client is created, so the application runs without it and without a key. Request configuration is plain dicts, which the
    SDK accepts, so tests exercise the exact request shape with a fake client and no network.
"""
import hashlib
import json
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from .privacy import CHANNEL_LLM, OutboundViolation, canonical_json, validate_outbound
from .secret_values import scrub
from .security_contract import DIRECTION_FROM_LLM, DIRECTION_TO_LLM, GateRequest, SecurityBlocked, UnavailableGate, require_allow

MAX_RESPONSE_CHARS = 20000


class LLMError(Exception):
    """`code` is stable and safe to log; the message never contains a credential, a prompt or a payload."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class LLMDisabledError(LLMError):
    def __init__(self):
        super().__init__("LLM_DISABLED", "the LLM is disabled (LLM_ENABLED is not true)")


@dataclass(frozen=True)
class Usage:
    """Token counts as reported by the provider (None when it reports none) and a cost ESTIMATE from operator-configured prices (None when no price is configured)."""
    input_tokens: object = None
    output_tokens: object = None
    total_tokens: object = None
    estimated_cost: object = None

    def plus(self, other):
        def add(a, b):
            return b if a is None else a if b is None else a + b
        return Usage(add(self.input_tokens, other.input_tokens), add(self.output_tokens, other.output_tokens), add(self.total_tokens, other.total_tokens),
                     add(self.estimated_cost, other.estimated_cost))

    def as_dict(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens, "total_tokens": self.total_tokens,
                "estimated_cost": None if self.estimated_cost is None else str(self.estimated_cost)}


@dataclass(frozen=True)
class ToolDeclaration:
    name: str
    description: str
    parameters: dict = field(default_factory=dict)       # JSON schema of the arguments


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LLMRequest:
    task: str
    prompt: str = field(repr=False)
    payload: dict = field(default_factory=dict, repr=False)      # structured, allowlisted facts only
    language: str = "en"
    system: str = field(default="", repr=False)                    # the registered, versioned instruction text
    response_schema: object = field(default=None, repr=False)      # JSON schema: ask for a structured JSON answer
    tools: tuple = ()                                              # ToolDeclaration: ask the model to REQUEST a tool
    tool_mode: str = "ANY"                                         # ANY: must request one of the tools | AUTO: may answer in text instead


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    provider: str
    usage: Usage = field(default_factory=Usage)
    parsed: object = None                                          # parsed JSON when a response_schema was given
    tool_calls: tuple = ()
    attempts: int = 1


class LLMAdapter(Protocol):
    name: str

    def generate(self, request: LLMRequest) -> LLMResponse: ...


class DisabledLLM:
    name = "disabled"

    def generate(self, request):
        raise LLMDisabledError()


class CallBudget:
    """Counts provider requests for ONE workflow. `reserve` raises before a request that would exceed the cap."""

    def __init__(self, limit):
        self.limit, self.used = int(limit), 0

    @property
    def remaining(self):
        return max(0, self.limit - self.used)

    def reserve(self):
        if self.used >= self.limit:
            raise LLMError("LLM_BUDGET_EXHAUSTED", "the per-workflow limit of %d model requests is used up" % self.limit)
        self.used += 1


def _status(exc):
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None) or getattr(exc, "status", None)
    return code if isinstance(code, int) else None


def classify(exc):
    """-> (error code, retryable). Classification is by status code or class name, so no SDK import is needed."""
    status, name = _status(exc), type(exc).__name__
    if isinstance(exc, TimeoutError) or "Timeout" in name or status in (408, 504):
        return "LLM_TIMEOUT", True
    if status == 429 or "RateLimit" in name or "ResourceExhausted" in name:
        return "LLM_RATE_LIMITED", True
    if isinstance(exc, ConnectionError) or "Connect" in name or "Network" in name or status in (500, 502, 503):
        return "LLM_UNAVAILABLE", True
    return "LLM_PROVIDER_ERROR", False


def _tokens(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def usage_from(out, config):
    um = getattr(out, "usage_metadata", None)
    if um is None:
        return Usage()
    tin, tout, total = _tokens(getattr(um, "prompt_token_count", None)), _tokens(getattr(um, "candidates_token_count", None)), _tokens(getattr(um, "total_token_count", None))
    thoughts = _tokens(getattr(um, "thoughts_token_count", None))
    if thoughts and tout is not None:
        tout += thoughts                               # thinking tokens are billed as output
    cost = None
    if (config.input_cost_per_mtok or config.output_cost_per_mtok) and tin is not None and tout is not None:
        cost = (Decimal(tin) * Decimal(str(config.input_cost_per_mtok)) + Decimal(tout) * Decimal(str(config.output_cost_per_mtok))) / Decimal(1000000)
    return Usage(tin, tout, total, cost)


def request_config(request, c):
    """The provider configuration for one request, as plain dicts (the SDK accepts them). Function calling is declared but never executed by the SDK."""
    cfg = {"temperature": c.temperature, "max_output_tokens": c.max_output_tokens}
    if request.system:
        cfg["system_instruction"] = request.system
    if request.response_schema is not None:
        cfg["response_mime_type"] = "application/json"
        cfg["response_json_schema"] = request.response_schema
    if request.tools:
        cfg["tools"] = [{"function_declarations": [{"name": t.name, "description": t.description, "parameters_json_schema": t.parameters} for t in request.tools]}]
        cfg["tool_config"] = {"function_calling_config": {"mode": request.tool_mode, "allowed_function_names": [t.name for t in request.tools]}}
        cfg["automatic_function_calling"] = {"disable": True}
    return cfg


def request_contents(request):
    """What is sent as the user turn: the task text, then the allowlisted payload as canonical JSON."""
    return request.prompt if not request.payload else "%s\n\n%s" % (request.prompt, canonical_json(request.payload))


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def gate_text(request):
    """The exact text a security gate is asked about for a request: the system text, then the user turn. Whoever attests a request digest uses this same function."""
    contents = request_contents(request)
    return contents if not request.system else request.system + "\n" + contents


def gate_digest(request):
    return _sha(gate_text(request))


class GeminiAdapter:
    name = "gemini"

    def __init__(self, config, gate=None, client_factory=None, sleep=time.sleep, guards=(), budget=None):
        self.config, self.gate, self._client_factory, self._sleep, self._client = config, gate or UnavailableGate(), client_factory, sleep, None
        self.guards, self.budget = tuple(guards), budget or CallBudget(config.max_calls_per_workflow)
        self.usage = Usage()                                         # running total for this workflow

    def _client_obj(self):
        if self._client is None:
            if self._client_factory:
                self._client = self._client_factory(self.config)
            else:
                try:
                    from google import genai               # official google-genai SDK, imported lazily
                    from google.genai import types
                except ImportError:
                    raise LLMError("LLM_SDK_MISSING", "the google-genai package is not installed (pip install google-genai)")
                self._client = genai.Client(api_key=self.config.api_key.reveal(), http_options=types.HttpOptions(timeout=int(self.config.timeout_seconds * 1000)))
        return self._client

    def _check_outbound(self, request):
        contents = request_contents(request)
        try:
            for text in (request.prompt, request.system):
                if text:
                    validate_outbound(text, CHANNEL_LLM)
            if request.payload:
                validate_outbound(request.payload, CHANNEL_LLM)
            for guard in self.guards:
                guard(contents)
                if request.system:
                    guard(request.system)
        except OutboundViolation as v:
            raise LLMError("LLM_OUTBOUND_REFUSED", str(v))
        text = gate_text(request)
        try:
            require_allow(self.gate, GateRequest(DIRECTION_TO_LLM, CHANNEL_LLM, text, _sha(text), request.task))
        except SecurityBlocked as b:
            raise LLMError("LLM_SECURITY_GATE_" + b.verdict.decision.upper(), str(b))

    def _inbound(self, out, request, attempts):
        c = self.config
        usage = usage_from(out, c)
        self.usage = self.usage.plus(usage)
        calls = []
        for fc in (getattr(out, "function_calls", None) or []):
            args = getattr(fc, "args", None)
            calls.append(ToolCall(str(getattr(fc, "name", "") or ""), dict(args) if isinstance(args, dict) else {}))
        try:
            text = getattr(out, "text", None) or ""
        except (ValueError, TypeError):                    # the SDK refuses .text on some candidate shapes
            text = ""
        if len(text) > MAX_RESPONSE_CHARS:
            raise LLMError("LLM_BAD_RESPONSE", "the response is longer than the %d characters this workflow accepts" % MAX_RESPONSE_CHARS)
        if text:
            try:
                require_allow(self.gate, GateRequest(DIRECTION_FROM_LLM, CHANNEL_LLM, text, _sha(text), request.task))
            except SecurityBlocked as b:
                raise LLMError("LLM_SECURITY_GATE_" + b.verdict.decision.upper(), str(b))
        parsed = None
        if request.response_schema is not None and not calls:
            try:
                parsed = json.loads(text)
            except ValueError:
                raise LLMError("LLM_BAD_RESPONSE", "the response is not valid JSON")
            if not isinstance(parsed, dict):
                raise LLMError("LLM_BAD_RESPONSE", "the response is not a JSON object")
        if request.tools and request.tool_mode == "ANY" and not calls:
            raise LLMError("LLM_BAD_RESPONSE", "the model did not request a tool")
        return LLMResponse(text, c.model, self.name, usage, parsed, tuple(calls), attempts)

    def generate(self, request):
        c = self.config
        if not c.enabled:
            raise LLMDisabledError()
        if not c.api_key:
            raise LLMError("LLM_NO_API_KEY", "LLM_API_KEY is not set")
        if not c.model:
            raise LLMError("LLM_NO_MODEL", "LLM_MODEL is not set; no model is chosen by default")
        self._check_outbound(request)
        client, attempt = self._client_obj(), 0
        while True:
            self.budget.reserve()
            try:
                out = client.models.generate_content(model=c.model, contents=request_contents(request), config=request_config(request, c))
            except Exception as exc:                                  # SDK error types vary; classification is by status code and class name
                code, retryable = classify(exc)
                if retryable and attempt < c.max_retries and self.budget.remaining:
                    attempt += 1
                    self._sleep(min(2 ** attempt, 8))
                    continue
                raise LLMError(code, "%s (%s): %s" % (code, type(exc).__name__, scrub(str(exc), [c.api_key])[:200]))
            return self._inbound(out, request, attempt + 1)


def build_llm(config, gate=None, client_factory=None, guards=(), sleep=time.sleep):
    if not config.enabled:
        return DisabledLLM()
    if config.provider == "gemini":
        return GeminiAdapter(config, gate=gate, client_factory=client_factory, guards=guards, sleep=sleep)
    raise LLMError("LLM_UNKNOWN_PROVIDER", "unsupported provider")
