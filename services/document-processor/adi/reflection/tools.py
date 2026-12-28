"""Controlled verification tools: a fixed, typed registry over checks that already exist locally.

What a model can do here is REQUEST a named tool with opaque arguments. Everything after that is local code:
  * the name must be in the registry of this workflow kind; the arguments must be exactly the declared ones, of the declared shape (a finding reference of THIS run, or an amount rule
    code the report compared); anything else is refused;
  * a tool has no argument that could carry a path, a query, a command, a URL or code, and the module imports no file, process, network or database facility (a test enforces it);
  * each tool re-runs deterministic checks on the verified result (the engine's own evidence check, the report verifier's arithmetic) and returns a verdict in a closed vocabulary:
    tool, ok, check, outcome, optional finding reference. Never a value, an item, a cell or a sentence;
  * every result passes the outbound policy, the closed vocabulary and the vault before it can be returned to the model;
  * the same request cannot run twice, and a run has a hard cap on executions.
There is no tool that sends a message, reads a credential or changes data. A model never receives a notification capability.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from ..llm import ToolDeclaration
from ..privacy import CHANNEL_LLM, OutboundViolation, validate_outbound
from ..reports import excel as X
from ..reports import pdf as D
from ..security_contract import DIRECTION_TOOL_CALL, GateRequest, SecurityBlocked, require_allow
from .vocab import validate_payload

MAX_EXECUTIONS = 6
MAX_REQUESTS_PER_ROUND = 3
OUTCOMES = ("CONSISTENT", "INCONSISTENT", "NOT_APPLICABLE", "EVIDENCE_MISSING", "UNRESOLVED_DIFFERENCE_REMAINS", "NONE_OPEN", "OPEN_ITEMS_PRESENT")


class ToolRefused(Exception):
    """A request that was not executed. `code` is stable and safe to show a model: it says why, never what."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ToolResult:
    tool: str
    ok: bool
    check: str
    outcome: str
    finding_ref: str = ""

    def as_payload(self):
        d = {"tool": self.tool, "ok": self.ok, "check": self.check, "outcome": self.outcome}
        if self.finding_ref:
            d["finding_ref"] = self.finding_ref
        return d


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    kinds: tuple
    finding_ref: str = "none"        # "none" | "optional" | "required"
    rule_id: str = "none"            # "none" | "required"


SPECS = (
    ToolSpec("recalculate_total", "Recalculate the positive and negative totals of one amount rule from the findings with exact arithmetic and compare them with the report.",
             ("excel",), rule_id="required"),
    ToolSpec("verify_matched_records", "Re-count the fully matched records and confirm none of them is also reported as a difference.", ("excel",)),
    ToolSpec("verify_evidence", "Re-check that a finding (or all findings) is backed by located evidence.", ("excel", "pdf"), finding_ref="optional"),
    ToolSpec("check_quantity_consistency", "Recompute every quantity difference (B minus A) and the quantity discrepancy count.", ("excel",)),
    ToolSpec("check_currency_consistency", "Confirm that amounts are shown only for one declared currency and every amount finding uses it.", ("excel",)),
    ToolSpec("check_unresolved_findings", "List which findings are unresolved, by reference and status.", ("excel", "pdf")),
    ToolSpec("check_outcome_consistency", "Confirm the overall assessment, outcome counts and review flag agree with the findings.", ("pdf",)),
)
BY_NAME = {s.name: s for s in SPECS}


def declarations(kind, rule_ids):
    out = []
    for s in SPECS:
        if kind not in s.kinds:
            continue
        props, req = {}, []
        if s.finding_ref != "none":
            props["finding_ref"] = {"type": "string", "description": "an opaque finding reference such as FND-001"}
            if s.finding_ref == "required":
                req.append("finding_ref")
        if s.rule_id != "none":
            props["rule_id"] = {"type": "string", "enum": list(rule_ids)}
            req.append("rule_id")
        out.append(ToolDeclaration(s.name, s.description, {"type": "object", "properties": props, "required": req}))
    return tuple(out)


class ToolRegistry:
    def __init__(self, ctx, vault, gate=None, max_executions=MAX_EXECUTIONS):
        self.ctx, self.vault, self.gate, self.max_executions = ctx, vault, gate, max_executions
        self.executed, self.log, self._seen, self._verification = 0, [], set(), None

    # -- what a model may ask for
    @property
    def rule_ids(self):
        if self.ctx.kind != "excel_reconciliation":
            return ()
        return tuple(x["rule_id"] for x in self.ctx.source["financial_summary"].get("fields", []) if x.get("compared"))

    def available(self):
        short = "excel" if self.ctx.kind == "excel_reconciliation" else "pdf"
        return tuple(s.name for s in SPECS if short in s.kinds)

    def declarations(self):
        return declarations("excel" if self.ctx.kind == "excel_reconciliation" else "pdf", self.rule_ids or ("none",))

    # -- validation
    def _validate(self, call):
        spec = BY_NAME.get(call.name)
        if spec is None:
            raise ToolRefused("UNKNOWN_TOOL")
        if call.name not in self.available():
            raise ToolRefused("NOT_PERMITTED")
        args = call.arguments
        if not isinstance(args, dict):
            raise ToolRefused("BAD_ARGUMENTS")
        allowed = {k for k, v in (("finding_ref", spec.finding_ref), ("rule_id", spec.rule_id)) if v != "none"}
        if set(args) - allowed:
            raise ToolRefused("BAD_ARGUMENTS")
        if spec.finding_ref == "required" and "finding_ref" not in args or spec.rule_id == "required" and "rule_id" not in args:
            raise ToolRefused("BAD_ARGUMENTS")
        if any(not isinstance(v, str) for v in args.values()):
            raise ToolRefused("BAD_ARGUMENTS")
        if "finding_ref" in args and self.ctx.finding(args["finding_ref"]) is None:
            raise ToolRefused("UNKNOWN_REFERENCE")
        if "rule_id" in args and args["rule_id"] not in self.rule_ids:
            raise ToolRefused("UNKNOWN_REFERENCE")
        return spec

    def execute(self, call):
        """-> list[ToolResult]. Raises ToolRefused; a refused request executes nothing and costs no execution."""
        spec = self._validate(call)
        key = (call.name, tuple(sorted(call.arguments.items())))
        if key in self._seen:
            raise ToolRefused("REPEATED_REQUEST")
        if self.executed >= self.max_executions:
            raise ToolRefused("TOOL_LIMIT")
        if self.gate is not None:
            try:
                require_allow(self.gate, GateRequest(DIRECTION_TOOL_CALL, CHANNEL_LLM, call.name + repr(sorted(call.arguments.items())), "", "tool"))
            except SecurityBlocked:
                raise ToolRefused("GATE_BLOCKED")
        self._seen.add(key)
        self.executed += 1
        results = getattr(self, "_" + spec.name)(call.arguments)
        payload = {"tool_results": [r.as_payload() for r in results]}
        try:
            validate_outbound(payload, CHANNEL_LLM)
            validate_payload(payload)
            self.vault.check_payload(payload)
        except OutboundViolation:
            raise ToolRefused("RESULT_BLOCKED")
        self.log.append(call.name)
        return results

    # -- shared
    def _verification_result(self):
        if self._verification is None:
            c = self.ctx
            self._verification = X.verify_excel_result(c.source, c.blobs) if c.kind == "excel_reconciliation" else D.verify_pdf_report(c.source)
        return self._verification

    def _checks(self, *ids):
        by = {c.id: c for c in self._verification_result().checks}
        return [by[i] for i in ids if i in by]

    def _verdict(self, tool, ids, check):
        found = self._checks(*ids)
        ok = bool(found) and all(c.ok for c in found)
        return [ToolResult(tool, ok, check, "CONSISTENT" if ok else "INCONSISTENT")]

    # -- Excel tools
    def _recalculate_total(self, args):
        rid = args["rule_id"]
        field_ = next(x for x in self.ctx.source["financial_summary"]["fields"] if x["rule_id"] == rid)
        ok = X.totals_agree(self.ctx.source["findings"], field_)
        out = [ToolResult("recalculate_total", ok, "FINANCIAL_TOTALS", "CONSISTENT" if ok else "INCONSISTENT")]
        manual = self.ctx.manual
        if manual is not None and manual.rule_id == rid:
            cmp_ = X.manual_comparison(self.ctx.source, manual)
            if cmp_ and not cmp_["agrees"]:
                out.append(ToolResult("recalculate_total", True, "MANUAL_FIGURE", "UNRESOLVED_DIFFERENCE_REMAINS"))
        return out

    def _verify_matched_records(self, args):
        return self._verdict("verify_matched_records", ("MATCHED_RECORDS", "MATCHED_NOT_IN_FINDINGS"), "MATCHED_RECORDS")

    def _check_quantity_consistency(self, args):
        findings = self.ctx.source["findings"]
        ok = True
        for f in findings:
            if (f.get("measure") or {}).get("kind") == "QUANTITY" and f.get("difference"):
                a, b = (f["values"].get(k) or {} for k in ("a", "b"))
                if X.dec(a.get("normalized")) is None or X.dec(b.get("normalized")) is None or X.dec(b["normalized"]) - X.dec(a["normalized"]) != X.dec(f["difference"].get("value")):
                    ok = False
        counted = self._checks("COUNTS_MATCH_FINDINGS")
        ok = ok and bool(counted) and all(c.ok for c in counted)
        return [ToolResult("check_quantity_consistency", ok, "QUANTITY_DIFFERENCES", "CONSISTENT" if ok else "INCONSISTENT")]

    def _check_currency_consistency(self, args):
        return self._verdict("check_currency_consistency", ("CURRENCY_CONSISTENT",) + tuple(c.id for c in self._verification_result().checks if c.id in ("CURRENCY_ON_FINDINGS", "NO_TOTALS_WHEN_WITHHELD")),
                             "CURRENCY_CONSISTENT")

    # -- both
    def _verify_evidence(self, args):
        ref = args.get("finding_ref", "")
        if ref:
            f = self.ctx.finding(ref)
            ok = f.evidence != "MISSING"
            outcome = "EVIDENCE_MISSING" if f.evidence == "MISSING" else ("NOT_APPLICABLE" if f.evidence == "NOT_REQUIRED" else "CONSISTENT")
            return [ToolResult("verify_evidence", ok, "EVIDENCE_PRESENT", outcome, ref)]
        ids = ("EVIDENCE_SELF_CHECK", "EVIDENCE_PRESENT", "EVIDENCE_RECHECK_FROM_FILES") if self.ctx.kind == "excel_reconciliation" else ("EVIDENCE_REFERENCES",)
        found = self._checks(*ids)
        ok = bool(found) and all(c.ok for c in found)
        return [ToolResult("verify_evidence", ok, "EVIDENCE_REFERENCES", "CONSISTENT" if ok else "EVIDENCE_MISSING")]

    def _check_unresolved_findings(self, args):
        open_ = [f for f in self.ctx.findings if f.status in ("AMBIGUOUS", "NOT_COMPARABLE", "REQUIRES_REVIEW", "MISSING_VALUE")]
        if not open_ and not self.ctx.bundle.verification.unresolved:
            return [ToolResult("check_unresolved_findings", True, "OPEN_STATUS", "NONE_OPEN")]
        out = [ToolResult("check_unresolved_findings", True, "OPEN_STATUS", f.status, f.ref) for f in open_[:10]]
        return out or [ToolResult("check_unresolved_findings", True, "OPEN_STATUS", "OPEN_ITEMS_PRESENT")]

    # -- PDF
    def _check_outcome_consistency(self, args):
        return self._verdict("check_outcome_consistency", ("OUTCOME_COUNTS", "ASSESSMENT_CONSISTENT", "OUTCOME_CONSISTENT_WITH_VALUES"), "ASSESSMENT_CONSISTENT")
