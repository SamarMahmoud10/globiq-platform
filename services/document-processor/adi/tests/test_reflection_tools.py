"""The controlled tool registry: typed, scoped, local, deterministic, privacy-checked, bounded."""
import ast
import copy
import unittest
from decimal import Decimal
from pathlib import Path

from adi import demo
from adi.llm import ToolCall
from adi.reflection import tools as T
from adi.reflection.context import build_context
from adi.reports import ManualFigure, ReportOptions, excel_report, pdf_report
from adi.security_contract import ALLOW, BLOCK, SecurityVerdict

RESULT = demo.excel_demo_result()[0]


def make(result=RESULT, manual=None, source=None, **kw):
    bundle = excel_report(result, ReportOptions(detail_level="detailed"), manual=manual)
    ctx = build_context("excel", source if source is not None else result, bundle, manual=manual)
    return ctx, T.ToolRegistry(ctx, ctx.vault(), **kw)


def call(name, **args):
    return ToolCall(name, args)


class ExecutionTests(unittest.TestCase):
    def test_every_excel_tool_runs_locally_and_returns_only_closed_vocabulary(self):
        ctx, reg = make(max_executions=10)
        first = ctx.findings[0].ref
        for c in (call("recalculate_total", rule_id="XR-AMT-PO"), call("verify_matched_records"), call("verify_evidence"), call("verify_evidence", finding_ref=first),
                  call("check_quantity_consistency"), call("check_currency_consistency"), call("check_unresolved_findings")):
            res = reg.execute(c)
            self.assertTrue(all(r.ok for r in res), (c, res))
            for r in res:
                self.assertIn(r.outcome, T.OUTCOMES)
                self.assertEqual(set(r.as_payload()) - {"finding_ref"}, {"tool", "ok", "check", "outcome"})

    def test_independent_recalculation_catches_a_total_that_was_changed_after_verification(self):
        tampered = copy.deepcopy(RESULT)
        next(x for x in tampered["financial_summary"]["fields"] if x["rule_id"] == "XR-AMT-PO")["positive_total"] = "53"     # the figure a person expected
        ctx, reg = make(source=tampered)
        res = reg.execute(call("recalculate_total", rule_id="XR-AMT-PO"))
        self.assertEqual((res[0].ok, res[0].outcome), (False, "INCONSISTENT"))

    def test_the_system_figure_is_recalculated_from_findings_and_a_manual_difference_stays_unresolved(self):
        ctx, reg = make(manual=ManualFigure("XR-AMT-PO", Decimal("53")))
        res = reg.execute(call("recalculate_total", rule_id="XR-AMT-PO"))
        self.assertEqual([(r.check, r.outcome, r.ok) for r in res], [("FINANCIAL_TOTALS", "CONSISTENT", True), ("MANUAL_FIGURE", "UNRESOLVED_DIFFERENCE_REMAINS", True)])
        self.assertEqual(ctx.placeholders["amount_po_positive"], "+52.000")

    def test_evidence_missing_for_one_finding_is_reported_by_reference(self):
        ctx, reg = make()
        f = ctx.findings[0]
        ctx.findings[0] = type(f)(f.ref, f.source_id, f.category, f.status, f.rule_id, f.measure, "MISSING", f.evidence_ref, f.listable)
        res = reg.execute(call("verify_evidence", finding_ref=f.ref))
        self.assertEqual((res[0].ok, res[0].outcome, res[0].finding_ref), (False, "EVIDENCE_MISSING", f.ref))

    def test_quantity_check_detects_a_wrong_stored_difference(self):
        bad = copy.deepcopy(RESULT)
        q = next(f for f in bad["findings"] if (f["measure"] or {}).get("kind") == "QUANTITY")
        q["difference"]["value"] = "9"
        ctx, reg = make(source=bad)
        self.assertFalse(reg.execute(call("check_quantity_consistency"))[0].ok)

    def test_pdf_tools(self):
        rep = demo.pdf_fixture("mismatch")
        ctx = build_context("pdf", rep, pdf_report(rep, ReportOptions(detail_level="detailed")))
        reg = T.ToolRegistry(ctx, ctx.vault())
        self.assertEqual(set(reg.available()), {"verify_evidence", "check_unresolved_findings", "check_outcome_consistency"})
        for c in (call("check_outcome_consistency"), call("verify_evidence"), call("check_unresolved_findings")):
            self.assertTrue(all(r.ok for r in reg.execute(c)))
        with self.assertRaises(T.ToolRefused) as e:
            reg.execute(call("recalculate_total", rule_id="XR-AMT-PO"))
        self.assertEqual(e.exception.code, "NOT_PERMITTED")


class RefusalTests(unittest.TestCase):
    def refuse(self, reg, c, code):
        with self.assertRaises(T.ToolRefused) as e:
            reg.execute(c)
        self.assertEqual(e.exception.code, code, c)
        return e.exception

    def test_invalid_requests_are_refused_and_execute_nothing(self):
        ctx, reg = make()
        cases = [(call("delete_everything"), "UNKNOWN_TOOL"), (call("send_whatsapp", to="x"), "UNKNOWN_TOOL"), (call("verify_evidence", path=r"C:\secret.xlsx"), "BAD_ARGUMENTS"),
                 (call("verify_evidence", finding_ref="FND-999"), "UNKNOWN_REFERENCE"), (call("verify_evidence", finding_ref="XF-0001"), "UNKNOWN_REFERENCE"),
                 (call("recalculate_total"), "BAD_ARGUMENTS"), (call("recalculate_total", rule_id="XR-AMT-RECEIVED"), "UNKNOWN_REFERENCE"),
                 (call("recalculate_total", rule_id="; DROP TABLE x"), "UNKNOWN_REFERENCE"), (call("verify_evidence", finding_ref=7), "BAD_ARGUMENTS"),
                 (call("verify_matched_records", finding_ref="FND-001"), "BAD_ARGUMENTS"), (ToolCall("verify_evidence", ["FND-001"]), "BAD_ARGUMENTS")]
        for c, code in cases:
            self.refuse(reg, c, code)
        self.assertEqual((reg.executed, reg.log), (0, []))

    def test_a_repeated_request_is_refused(self):
        _, reg = make()
        reg.execute(call("verify_matched_records"))
        self.refuse(reg, call("verify_matched_records"), "REPEATED_REQUEST")
        self.assertEqual(reg.executed, 1)

    def test_the_execution_cap_holds(self):
        ctx, reg = make(max_executions=2)
        reg.execute(call("verify_matched_records"))
        reg.execute(call("check_currency_consistency"))
        self.refuse(reg, call("check_quantity_consistency"), "TOOL_LIMIT")

    def test_the_security_gate_can_veto_a_request(self):
        class Gate:
            name = "t"

            def inspect(self, r):
                return SecurityVerdict(BLOCK, "t")
        _, reg = make(gate=Gate())
        self.refuse(reg, call("verify_matched_records"), "GATE_BLOCKED")

    def test_a_result_that_would_carry_a_confidential_value_is_blocked(self):
        ctx, reg = make()
        reg.vault = type(ctx.vault())({"x": "OPEN_ITEMS_PRESENT_SECRET"}, exempt=[])      # a vault that holds the outcome word itself
        reg.vault._strings.add("none_open")
        self.refuse(reg, call("check_unresolved_findings"), "RESULT_BLOCKED")

    def test_declarations_expose_only_the_registry_with_closed_arguments(self):
        ctx, reg = make()
        decl = {d.name: d for d in reg.declarations()}
        self.assertEqual(set(decl), set(reg.available()))
        self.assertEqual(decl["recalculate_total"].parameters["properties"]["rule_id"]["enum"], ["XR-AMT-PO"])
        for d in decl.values():
            self.assertEqual(set(d.parameters["properties"]) - {"finding_ref", "rule_id"}, set())


class NoAmbientAuthorityTests(unittest.TestCase):
    FORBIDDEN = {"os", "sys", "subprocess", "socket", "sqlite3", "pathlib", "shutil", "urllib", "http", "ssl", "ctypes", "importlib", "builtins", "pickle", "requests", "httpx",
                 "twilio", "google", "io", "tempfile", "glob"}

    def test_the_tool_module_imports_no_file_process_network_or_database_facility(self):
        tree = ast.parse((Path(T.__file__)).read_text(encoding="utf-8"))
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                names.add(n.module.split(".")[0])
        self.assertEqual(names & self.FORBIDDEN, set())
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertEqual(calls & {"open", "exec", "eval", "compile", "__import__", "input"}, set())

    def test_no_tool_can_reach_a_notification_or_credential(self):
        self.assertFalse([s.name for s in T.SPECS if any(w in s.name for w in ("send", "notify", "whatsapp", "twilio", "key", "token", "file", "read", "write", "exec", "shell"))])


if __name__ == "__main__":
    unittest.main()
