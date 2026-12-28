"""ADI-03 commands: `reflect` and `llm-smoke`.

This is the only module outside `adi.reflection` that imports the LLM adapter, and `adi.__main__` loads it only when one of these two commands runs. Every other command (config,
preview, send, smoke-test, status, list, resolve) therefore cannot reach a model, whatever the environment says; a test proves it.

Nothing here contacts a model unless the operator ran `reflect` with LLM_ENABLED=true and REFLECTION_ENABLED=true (and a key and a model), or ran `llm-smoke --authorize-live`.
"""
import dataclasses
import json
import time

from . import config as C
from .delivery import build_report
from .llm import CallBudget, GeminiAdapter, LLMError, LLMRequest, ToolDeclaration, gate_digest
from .privacy import CHANNEL_LLM, OutboundViolation, validate_outbound
from .reflection import workflow as W
from .reflection.context import build_context
from .reflection.gate import StructuralPolicyGate

EXIT_OK, EXIT_REFUSED, EXIT_NOT_APPROVED, EXIT_PROVIDER, EXIT_UNREVIEWED = 0, 2, 3, 4, 5
CLIENT_FACTORY = None          # tests set a fake client factory here; in normal use the official SDK client is created on the first real request

SMOKE_STRUCTURED = "This is a synthetic connectivity test and contains no real data. Reply with a JSON object that has the key ok set to true."
SMOKE_TOOL = "This is a synthetic connectivity test and contains no real data. Call the tool named smoke_echo with the argument label set to ping."
SMOKE_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
SMOKE_DECLARATION = ToolDeclaration("smoke_echo", "Echo a short synthetic label", {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]})


def _blockers(problems):
    for code, why in problems:
        print("   blocked by %-22s %s" % (code, why))


def run_reflect(args, cfg, source_fn, manual_fn, options_fn, print_bundle, send_flow):
    print("mode          %s" % C.execution_mode(cfg).describe())
    problems = C.reflection_problems(cfg)
    if problems:
        print("REFLECTION NOT RUN: this configuration cannot run a model-assisted review. Nothing was sent anywhere.")
        _blockers(problems)
        print("To use the deterministic report only: python -m adi preview|send %s ..." % args.kind)
        return EXIT_REFUSED
    kind, data, blobs, data_class = source_fn(args)
    args.data_class = data_class
    manual = manual_fn(args)
    bundle = build_report(kind, data, options_fn(args), blobs, manual)             # deterministic verification first; raises ReportRefused when it fails
    ctx = build_context(kind, data, bundle, blobs, manual)
    out = W.run_reflection(ctx, cfg, client_factory=CLIENT_FACTORY)
    u = out.usage
    print("reflection    %s (%s) | revisions %d | model requests %d | tools run %d (refused %d) | %.1f s" % (out.status, out.reason or "-", out.rounds, out.llm_calls, out.tool_executions,
                                                                                                   len(out.tool_refusals), out.latency_seconds))
    print("tokens        %s | estimated cost %s" % ("in %s / out %s" % (u.input_tokens, u.output_tokens) if u.input_tokens is not None else "not reported by the provider",
                                                    "%s (from your configured prices)" % u.estimated_cost if u.estimated_cost is not None else "not estimated"))
    print("security      %s" % ", ".join("%s: %s" % (k, v) for k, v in out.security.items()))
    print("note          a model-assisted review is advice, never proof; every value in the text below comes from local verified results")
    if not out.reviewed:
        print("UNREVIEWED    the review step did not complete; the text below is the unchanged deterministic report, labelled as such")
    elif out.status == W.ESCALATED:
        print("ESCALATED     human review is required before this result is relied on")
    shown = dataclasses.replace(bundle, text=out.text)
    print_bundle(shown)
    if getattr(args, "record", None):
        with open(args.record, "w", encoding="utf-8") as f:
            json.dump(out.record(), f, indent=2)
        print("run record    written to %s (no report text, no values)" % args.record)
    if args.approve or args.send:
        return send_flow(args, cfg, shown, unreviewed=not out.reviewed)
    return EXIT_OK if out.reviewed else EXIT_UNREVIEWED


def run_llm_smoke(args, cfg):
    m = cfg.llm
    print("mode          %s" % C.execution_mode(cfg).describe())
    problems = [(c, w) for c, w in C.reflection_problems(cfg) if c in ("LLM_DISABLED", "LLM_NO_API_KEY", "LLM_NO_MODEL")]
    if problems:
        print("SMOKE TEST NOT RUN: the LLM is not configured. Nothing was sent anywhere.")
        _blockers(problems)
        return EXIT_REFUSED
    requests = [LLMRequest("smoke_structured", SMOKE_STRUCTURED, response_schema=SMOKE_SCHEMA), LLMRequest("smoke_tool", SMOKE_TOOL, tools=(SMOKE_DECLARATION,))]
    try:
        for r in requests:
            validate_outbound(r.prompt, CHANNEL_LLM)
    except OutboundViolation as v:                                    # cannot happen with the fixed texts; fail closed anyway
        print("REFUSED: %s" % v)
        return EXIT_REFUSED
    print("provider      %s | model %s (set by LLM_MODEL; this tool never chooses one)" % (m.provider, m.model))
    print("plan          2 requests, at most %d output tokens each, no retries beyond the 2-request cap:" % m.max_output_tokens)
    print("              1. structured JSON answer: \"%s\"" % SMOKE_STRUCTURED)
    print("              2. function calling:       \"%s\"" % SMOKE_TOOL)
    print("data          none: the texts above are fixed and synthetic; no document, value, identifier or credential is part of them")
    if not args.authorize_live:
        print("\nNOT SENT. Re-run with --authorize-live to authorise these two requests to the provider (they use your API key and may be billed).")
        return EXIT_NOT_APPROVED
    gate = StructuralPolicyGate()
    for r in requests:
        gate.attest(gate_digest(r))
    adapter = GeminiAdapter(m, gate=gate, client_factory=CLIENT_FACTORY, budget=CallBudget(2))
    failures = 0
    for r in requests:
        t0 = time.monotonic()
        try:
            resp = adapter.generate(r)
        except LLMError as e:
            failures += 1
            print("%-18s FAILED %s: %s" % (r.task, e.code, e))
            continue
        ok = (resp.parsed or {}).get("ok") is True if r.response_schema else bool(resp.tool_calls) and resp.tool_calls[0].name == "smoke_echo"
        failures += 0 if ok else 1
        print("%-18s %s | %.1f s | tokens in %s / out %s" % (r.task, "OK" if ok else "UNEXPECTED ANSWER", time.monotonic() - t0, resp.usage.input_tokens, resp.usage.output_tokens))
    u = adapter.usage
    print("total         tokens in %s / out %s | estimated cost %s" % (u.input_tokens, u.output_tokens, u.estimated_cost if u.estimated_cost is not None else "not estimated"))
    print("meaning       this shows that the key, the model name and the request shapes work. It says nothing about report quality: that is measured only by the evaluation, and only on mocks so far.")
    return EXIT_OK if not failures else EXIT_PROVIDER
