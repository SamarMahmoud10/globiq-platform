"""The bounded evaluator-optimizer workflow.

    verified report -> privacy-approved context -> initial draft -> [ critique -> optional local tools -> revised draft ] x N -> closing critique -> final deterministic
    validation -> local assembly

Termination (every run ends in exactly one of these, recorded as `reason`):
  ACCEPTED             a locally valid draft was accepted by the critique                                   -> REFLECTED
  CRITIQUE_ESCALATED   the critique says the draft cannot be made reliable                                  -> REFLECTED_ESCALATED (human review required)
  TOOL_DISAGREEMENT    a local re-check disagreed with the report                                           -> REFLECTED_ESCALATED (human review required)
  MAX_ITERATIONS       the configured number of revisions was used and the draft is still not accepted       -> FALLBACK_UNREVIEWED
  BUDGET_EXHAUSTED     LLM_MAX_CALLS_PER_WORKFLOW would be exceeded                                          -> FALLBACK_UNREVIEWED
  NO_PROGRESS          a revision repeated an earlier draft                                                  -> FALLBACK_UNREVIEWED
  LLM_ERROR:<code>, OUTBOUND_REFUSED:<codes>, CRITIQUE_INVALID, DRAFT_INVALID, FINAL_VALIDATION_FAILED, NOT_CONFIGURED:<codes>  -> FALLBACK_UNREVIEWED

A reflection is advice, never proof. It cannot change a number, a finding or a verification status: it only orders and selects controlled claims that local code validates and renders.
When anything fails the original deterministic report is returned unchanged except for one label line saying the review step did not complete; it is never presented as reviewed and is
never sent without the same approval any report needs.
"""
import hashlib
import time
from dataclasses import dataclass, field

from ..config import reflection_problems
from ..llm import LLMError, Usage, build_llm
from ..privacy import CHANNEL_LLM, OutboundViolation, canonical_json, validate_outbound
from . import claims as K
from .gate import build_gate
from .prompts import PromptRenderer, inventory, public_text
from .tools import MAX_REQUESTS_PER_ROUND, ToolRefused, ToolRegistry
from .vocab import validate_payload

REFLECTED, ESCALATED, FALLBACK = "REFLECTED", "REFLECTED_ESCALATED", "FALLBACK_UNREVIEWED"
TOOL_ISSUES = ("NEEDS_RECALCULATION", "EVIDENCE_UNVERIFIED", "UNRESOLVED_NOT_STATED", "INCONSISTENT_STATUS")
SYNTHETIC = {"OVER_BUDGET": "ORGANIZATION", "OUTPUT_POLICY": "UNSUPPORTED_CLAIM", "MISSING_MANDATORY_FACT": "MISSING_MANDATORY_FACT", "MISSING_FINDING": "MISSING_FINDING", "SECTION_MISMATCH": "ORGANIZATION", "DUPLICATE_FACT": "ORGANIZATION",
             "DUPLICATE_FINDING": "ORGANIZATION", "DUPLICATE_NOTE": "ORGANIZATION"}


class _Stop(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass
class ReflectionOutcome:
    status: str
    reason: str
    text: str                       # the report to show: reflected, or the unchanged deterministic one with the unreviewed label
    deterministic_text: str         # the original deterministic report, byte for byte
    rounds: int = 0
    llm_calls: int = 0
    tool_executions: int = 0
    tool_refusals: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_seconds: float = 0.0
    trace: list = field(default_factory=list)
    security: dict = field(default_factory=dict)
    draft: object = None

    @property
    def reviewed(self):
        return self.status in (REFLECTED, ESCALATED)

    def record(self):
        """A JSON-safe run record with no report text, no values and no model content: what happened and what it cost."""
        return {"status": self.status, "reason": self.reason, "rounds": self.rounds, "llm_calls": self.llm_calls, "tool_executions": self.tool_executions,
                "tool_refusals": list(self.tool_refusals), "usage": self.usage.as_dict(), "latency_seconds": round(self.latency_seconds, 3), "security": dict(self.security),
                "prompts": inventory(), "steps": list(self.trace), "text_sha256": hashlib.sha256(self.text.encode("utf-8")).hexdigest(),
                "deterministic_sha256": hashlib.sha256(self.deterministic_text.encode("utf-8")).hexdigest()}


def _digest(draft):
    return hashlib.sha256(canonical_json(draft).encode("utf-8")).hexdigest()


def check_critique(c, ctx):
    """-> the critique, or None when it is not in the exact structure. A critique can only name known references."""
    try:
        if not isinstance(c, dict) or set(c) != {"verdict", "issues", "human_review_recommended"} or c["verdict"] not in K.VERDICTS or not isinstance(c["human_review_recommended"], bool):
            return None
        if not isinstance(c["issues"], list) or len(c["issues"]) > 10:
            return None
        known = {s for s, _ in ctx.segments} | {f.ref for f in ctx.findings}
        for i in c["issues"]:
            if not isinstance(i, dict) or set(i) - {"issue_code", "ref", "severity"} or i.get("issue_code") not in K.ISSUE_CODES or i.get("severity") not in K.SEVERITIES:
                return None
            if "ref" in i and (not isinstance(i["ref"], str) or (i["ref"] and i["ref"] not in known)):
                return None
        return c
    except (TypeError, KeyError):
        return None


def synthetic_critique(errors):
    issues, seen = [], set()
    for e in errors:
        code = SYNTHETIC.get(e, "UNSUPPORTED_CLAIM" if e not in ("SCHEMA", "TOO_MANY_CLAIMS") else "OTHER")
        if code not in seen:
            seen.add(code)
            issues.append({"issue_code": code, "severity": "HIGH"})
    return {"verdict": "REVISE", "issues": issues, "human_review_recommended": False}


class Reflection:
    def __init__(self, ctx, cfg, client_factory=None, llm=None, sentinelx=None, sleep=time.sleep, clock=time.monotonic):
        self.ctx, self.cfg, self.clock = ctx, cfg, clock
        self.vault = ctx.vault(public_text())
        probe = ToolRegistry(ctx, self.vault)
        self.gate, self.structural = build_gate(probe.available(), sentinelx)
        self.registry = ToolRegistry(ctx, self.vault, gate=self.gate)
        self.renderer = PromptRenderer(ctx, self.vault, self.structural, self.registry)
        self.llm = llm or build_llm(cfg.llm, gate=self.gate, client_factory=client_factory, guards=(self.vault.check_outbound,), sleep=sleep)
        self.state, self.calls, self.trace, self.usage, self.refusals, self.rounds = K.DraftState(), 0, [], Usage(), [], 0

    # -- model calls, always counted against the workflow cap
    def _call(self, step, request):
        if self.calls >= self.cfg.llm.max_calls_per_workflow:
            raise _Stop("BUDGET_EXHAUSTED")
        self.calls += 1
        t0 = self.clock()
        resp = self.llm.generate(request)
        self.usage = self.usage.plus(resp.usage)
        self.trace.append({"step": step, "ms": round((self.clock() - t0) * 1000), "input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens,
                           "attempts": resp.attempts})
        return resp

    def _remaining(self):
        return self.cfg.llm.max_calls_per_workflow - self.calls

    def _tools_round(self, issues, draft, iteration):
        """The model REQUESTS tools; local code validates and runs them. -> list of result payloads for the revision prompt."""
        resp = self._call("tool_selection", self.renderer.tool_selection(issues, draft, iteration))
        results, ok_by_tool = [], {}
        for n, call in enumerate(resp.tool_calls):
            if n >= MAX_REQUESTS_PER_ROUND:
                self.refusals.append("TOOL_LIMIT")
                continue
            try:
                out = self.registry.execute(call)
            except ToolRefused as r:
                self.refusals.append(r.code)
                self.trace.append({"step": "tool_refused", "code": r.code})
                continue
            self.trace.append({"step": "tool", "name": call.name, "ok": all(x.ok for x in out)})
            for x in out:
                results.append(x.as_payload())
                ok_by_tool[x.tool] = ok_by_tool.get(x.tool, True) and x.ok
        for tool, ok in ok_by_tool.items():
            if ok:
                self.state.ok_tools.add(tool)
            else:
                self.state.escalated = True
        return results

    def _local(self, draft):
        """Local validation plus a trial assembly: a draft that validates but cannot be rendered (over the length budget, refused by the notification policy) is not valid."""
        chk = K.validate_draft(draft, self.ctx, self.state)
        if chk.ok:
            try:
                K.assemble(draft, self.ctx, self.state, REFLECTED, self.rounds)
            except ValueError as e:
                chk.ok, chk.errors = False, ["OVER_BUDGET" if "OVER_BUDGET" in str(e) else "OUTPUT_POLICY"]
        return chk

    def _echo(self, draft):
        """The draft to show the model again: its own, when it can be described in the closed vocabulary (so it can fix it); otherwise the canonical one."""
        try:
            validate_payload({"draft": draft})
            validate_outbound({"draft": draft}, CHANNEL_LLM)         # a draft whose own text carries a contact, link, path or key never goes back to the model
            return draft
        except OutboundViolation:
            return self.ctx.baseline_draft()

    # -- the loop
    def _loop(self):
        max_rounds = self.cfg.reflection.max_iterations
        resp = self._call("draft", self.renderer.draft())
        draft, rounds, seen = resp.parsed, 0, set()
        seen.add(_digest(draft))
        while True:
            local = self._local(draft)
            if local.ok:
                crit = check_critique(self._call("critique", self.renderer.critique(draft, rounds + 1)).parsed, self.ctx)
                if crit is None:
                    raise _Stop("CRITIQUE_INVALID")
                if crit["verdict"] == "ESCALATE":
                    self.state.human_review = True
                    return draft, rounds, "CRITIQUE_ESCALATED"
                if crit["verdict"] == "ACCEPT" and not any(i["severity"] != "LOW" for i in crit["issues"]):
                    if crit["human_review_recommended"] and isinstance(draft, dict):
                        draft = dict(draft, human_review_recommended=True)
                    return draft, rounds, "ACCEPTED"
            else:
                crit = synthetic_critique(local.errors)
            if rounds >= max_rounds:
                raise _Stop("MAX_ITERATIONS")
            results = []
            if any(i["issue_code"] in TOOL_ISSUES for i in crit["issues"]) and self._remaining() >= 3:
                results = self._tools_round(crit["issues"], draft if isinstance(draft, dict) else self.ctx.baseline_draft(), rounds + 1)
                if self.state.escalated:
                    return draft, rounds, "TOOL_DISAGREEMENT"
            if self._remaining() < 2:                        # a revision and the closing critique both have to fit
                raise _Stop("BUDGET_EXHAUSTED")
            revised = self._call("revise", self.renderer.revise(self._echo(draft), crit, results, rounds + 1)).parsed
            rounds += 1
            self.rounds = rounds
            d = _digest(revised)
            if d in seen:
                raise _Stop("NO_PROGRESS")
            seen.add(d)
            draft = revised

    def run(self):
        t0 = self.clock()
        det = self.ctx.bundle.text
        status, reason, text, rounds, draft = FALLBACK, "", "", 0, None
        problems = reflection_problems(self.cfg)
        try:
            if problems:
                raise _Stop("NOT_CONFIGURED:" + ",".join(c for c, _ in problems))
            draft, rounds, reason = self._loop()
            status = ESCALATED if (self.state.escalated or self.state.human_review) else REFLECTED
            use = draft if self._local(draft).ok else self.ctx.baseline_draft()
            text, _chk = K.assemble(use, self.ctx, self.state, status, rounds)
        except _Stop as s:
            status, reason = FALLBACK, s.reason
        except LLMError as e:
            status, reason = FALLBACK, "BUDGET_EXHAUSTED" if e.code == "LLM_BUDGET_EXHAUSTED" else "LLM_ERROR:" + e.code
        except OutboundViolation as v:
            status, reason = FALLBACK, "OUTBOUND_REFUSED:" + ",".join(v.codes)
        except ValueError:                                    # the final deterministic validation or assembly refused the draft
            status, reason = FALLBACK, "FINAL_VALIDATION_FAILED"
        if status == FALLBACK:
            text, draft, rounds = K.fallback_text(self.ctx), None, self.rounds
        self.trace.append({"step": "end", "status": status, "reason": reason})
        return ReflectionOutcome(status, reason, text, det, rounds, self.calls, self.registry.executed, self.refusals, self.usage, self.clock() - t0, self.trace,
                                 self.gate.status() or {"gates": "not consulted"}, draft)


def run_reflection(ctx, cfg, **kw):
    """Run the bounded workflow for one verified report. Always returns an outcome; never raises for a model, provider or validation failure."""
    return Reflection(ctx, cfg, **kw).run()
