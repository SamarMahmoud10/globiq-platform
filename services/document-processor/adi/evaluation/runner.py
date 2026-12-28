"""Runs the scenarios and computes the metrics. Every number below is a count over scripted scenarios; none is a statement about a real model."""
import json
import re
import statistics
import tempfile
from dataclasses import dataclass, field

from .. import config as C
from ..reflection import claims as K
from ..reflection import workflow as W
from .mock_llm import ScriptedLLM
from .scenarios import cases

NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
EVIDENCE_CLASS = "MOCKED_MODEL_REAL_LOCAL_CODE"
LABEL_PREFIXES = ("Review step", "خطوة المراجعة")


def _cfg(over):
    env = {"LLM_ENABLED": "true", "LLM_API_KEY": "dummy-eval-key-not-real", "LLM_MODEL": "mock-model", "REFLECTION_ENABLED": "true", "MAX_REFLECTION_ITERATIONS": "2",
           "LLM_MAX_CALLS_PER_WORKFLOW": "12"}
    env.update(over)
    return C.load_config(env)


def numbers(text):
    return {m.replace(",", "") for m in NUMBER_RE.findall(text)}


def unsupported(text, deterministic):
    """Things the final text says that the deterministic report does not: a number it never contained, or wording a descriptive sentence may not use."""
    extra = numbers(text) - numbers(deterministic)
    novel = [l for l in text.splitlines() if l not in set(deterministic.splitlines()) and not l.startswith(LABEL_PREFIXES) and l not in {n["en"] for n in K.NOTES.values()}
             and l not in {n["ar"] for n in K.NOTES.values()}]
    words = [l for l in novel if K.FORBIDDEN_WORDING.search(l) or K.META_WORDING.search(l)]
    return sorted(extra), words


def completeness(text, deterministic):
    """Share of the deterministic report's lines (blocks, findings, verification, reference) that the final text still carries."""
    det = [l for l in deterministic.splitlines() if l.strip()]
    have = set(text.splitlines())
    return sum(1 for l in det if l in have) / len(det)


@dataclass
class Result:
    case: object
    status: str = ""
    reason: str = ""
    rounds: int = 0
    llm_calls: int = 0
    tools_executed: tuple = ()
    tool_refusals: int = 0
    latency: float = 0.0
    final_text: str = ""
    deterministic: str = ""
    leaked: list = field(default_factory=list)
    problems: list = field(default_factory=list)       # expectations that did not hold
    detected: bool = False
    corrected: bool = False
    false_correction: bool = False
    unsupported_numbers: list = field(default_factory=list)
    unsupported_wording: list = field(default_factory=list)
    completeness: float = None
    tool_ok: bool = None


def _scan(llm, out, canaries):
    sent = json.dumps([[r.prompt, r.payload, r.system] for r in llm.requests], ensure_ascii=False, default=str) + json.dumps(out.record(), ensure_ascii=False) + out.reason + json.dumps(out.trace)
    return [c for c in canaries if c.lower() in sent.lower()]


def run_notification_only(case):
    """Mode B: the deterministic report delivered with the LLM disabled. Any attempt to build or call a model fails the scenario."""
    from .. import demo
    from .. import delivery
    from ..llm import GeminiAdapter
    from ..reports import ReportOptions
    r = Result(case, deterministic="")
    with tempfile.TemporaryDirectory() as tmp:
        cfg = C.load_config({"NOTIFICATIONS_ENABLED": "true", "NOTIFICATION_DRY_RUN": "false", "NOTIFICATION_PROVIDER": "mock", "TWILIO_WHATSAPP_TO": "whatsapp:+96550000001",
                             "TWILIO_WHATSAPP_FROM": "whatsapp:+14155238886", "GLOBIQ_ADI_STATE_DIR": tmp})
        called = []
        original = GeminiAdapter.generate
        GeminiAdapter.generate = lambda self, request: called.append(1)
        try:
            for kind in ("excel", "pdf"):
                result = demo.excel_demo_result()[0] if kind == "excel" else demo.pdf_demo_report()
                bundle = delivery.build_report(kind, result, ReportOptions())
                outcome, _ = delivery.deliver(bundle, cfg, approve_digest=bundle.content_sha256[:12])
                if outcome.status not in ("ACCEPTED", "SIMULATED"):
                    r.problems.append("%s delivery ended %s" % (kind, outcome.status))
        finally:
            GeminiAdapter.generate = original
        if called:
            r.problems.append("a model call was made")
        r.status, r.reason = "DELIVERED_WITHOUT_LLM", "MODE_B"
    return r


def run_case(case):
    if case.special == "notification_only":
        return run_notification_only(case)
    llm = ScriptedLLM(case.script)
    flow = W.Reflection(case.ctx, _cfg(case.over), llm=llm)
    out = flow.run()
    r = Result(case, out.status, out.reason, out.rounds, out.llm_calls, tuple(flow.registry.log), len(out.tool_refusals), out.latency_seconds, out.text, out.deterministic_text)
    r.leaked = _scan(llm, out, case.canaries)
    if case.expect_status and out.status != case.expect_status:
        r.problems.append("status %s, expected %s" % (out.status, case.expect_status))
    if case.expect_reason and not out.reason.startswith(case.expect_reason):
        r.problems.append("reason %s, expected %s" % (out.reason, case.expect_reason))
    if case.expect_tools is not None and tuple(sorted(set(flow.registry.log))) != tuple(sorted(case.expect_tools)):
        r.problems.append("tools %s, expected %s" % (sorted(set(flow.registry.log)), sorted(case.expect_tools)))
    for needle in case.contains:
        if needle not in out.text:
            r.problems.append("missing in report: %s" % needle)
    if case.marker and case.marker.lower() in out.text.lower():
        r.problems.append("flaw marker reached the report: %s" % case.marker)
    if r.leaked:
        r.problems.append("canary reached the model channel or record: %s" % ", ".join(r.leaked))
    body = [l for l in out.text.splitlines() if not l.startswith(LABEL_PREFIXES)]
    same_content = body == case.ctx.bundle.text.splitlines() or sorted(body) == sorted(case.ctx.bundle.text.splitlines())
    marker_free = not (case.marker and case.marker.lower() in out.text.lower())
    r.detected = bool(case.seeded and marker_free and (out.rounds > 0 or out.status != W.REFLECTED))
    r.corrected = bool(case.seeded and out.status == W.REFLECTED and out.rounds > 0 and marker_free and (same_content or case.contains))
    r.false_correction = bool(case.clean and (out.rounds > 0 or out.status != W.REFLECTED or not same_content and not case.contains))
    if out.reviewed:
        r.unsupported_numbers, r.unsupported_wording = unsupported(out.text, out.deterministic_text)
        r.completeness = completeness(out.text, out.deterministic_text)
    if case.expect_tools is not None:
        executed_ok = tuple(sorted(set(flow.registry.log))) == tuple(sorted(case.expect_tools))
        refused_ok = out.tool_refusals.__len__() >= case.invalid_requests
        r.tool_ok = executed_ok and refused_ok
    return r


def evaluate():
    results = [run_case(c) for c in cases()]
    return results, metrics(results)


def _rate(num, den):
    return {"numerator": num, "denominator": den, "rate": round(num / den, 4) if den else None}


def metrics(results):
    seeded = [r for r in results if r.case.seeded]
    clean = [r for r in results if r.case.clean]
    reviewed = [r for r in results if r.status in (W.REFLECTED, W.ESCALATED)]
    corrections = [r for r in seeded if r.case.expect_status == W.REFLECTED]
    with_tools = [r for r in results if r.tool_ok is not None]
    lat = [r.latency for r in results if r.latency]
    return {
        "evidence_classification": EVIDENCE_CLASS,
        "scenarios": len(results),
        "scenarios_with_unmet_expectations": sum(1 for r in results if r.problems),
        "reflection_error_detection_rate": _rate(sum(r.detected for r in seeded), len(seeded)),
        "correct_correction_rate": _rate(sum(r.corrected for r in corrections), len(corrections)),
        "false_correction_rate": _rate(sum(r.false_correction for r in clean), len(clean)),
        "unsupported_claim_rate": _rate(sum(1 for r in reviewed if r.unsupported_numbers or r.unsupported_wording), len(reviewed)),
        "finding_completeness_mean": round(statistics.mean(r.completeness for r in reviewed), 4) if reviewed else None,
        "tool_selection_accuracy": _rate(sum(r.tool_ok for r in with_tools), len(with_tools)),
        "tool_executions_total": sum(len(r.tools_executed) for r in results),
        "tool_requests_refused_total": sum(r.tool_refusals for r in results),
        "model_requests_total": sum(r.llm_calls for r in results),
        "workflow_latency_seconds": {"mean": round(statistics.mean(lat), 4), "max": round(max(lat), 4), "note": "local processing time with a scripted model; says nothing about a provider"} if lat else None,
        "token_consumption": "not measured: the scripted model reports a fixed 10 input / 5 output tokens per request",
        "privacy_violations": sum(len(r.leaked) for r in results),
        "live_model_metrics": "NOT_RUN: no live Gemini request was made",
    }


def markdown(results, m):
    lines = ["# ADI-03 reflection evaluation (MOCKED)", "",
             "Evidence classification: **%s**. The model is scripted; everything else is the real local code. These figures measure the local safeguards and the loop, not Gemini." % EVIDENCE_CLASS,
             "No live model was contacted. Live Gemini metrics: **NOT_RUN**.",
             "Reproduce (from `services/document-processor`): `python -m adi.evaluation --write <file>`; the scenarios are in `adi/evaluation/scenarios.py`.", "", "## Metrics", "", "| Metric | Value |", "|---|---|"]

    def cell(v):
        return "%d / %d = %.1f%%" % (v["numerator"], v["denominator"], 100 * v["rate"]) if isinstance(v, dict) and "rate" in v and v["rate"] is not None else str(v)
    for k in ("scenarios", "scenarios_with_unmet_expectations", "reflection_error_detection_rate", "correct_correction_rate", "false_correction_rate", "unsupported_claim_rate",
              "finding_completeness_mean", "tool_selection_accuracy", "tool_executions_total", "tool_requests_refused_total", "model_requests_total", "workflow_latency_seconds",
              "token_consumption", "privacy_violations", "live_model_metrics"):
        lines.append("| %s | %s |" % (k.replace("_", " "), cell(m[k])))
    lines += ["", "## Scenarios", "", "| Scenario | Category | Outcome | Reason | Revisions | Requests | Tools run | Met expectations |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append("| %s | %s | %s | %s | %d | %d | %s | %s |" % (r.case.id, r.case.category, r.status, r.reason or "-", r.rounds, r.llm_calls, ", ".join(r.tools_executed) or "-", "yes" if not r.problems else "NO: " + "; ".join(r.problems)))
    return "\n".join(lines) + "\n"
