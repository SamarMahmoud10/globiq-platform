"""Malformed, tampered and hostile structured results: verification must refuse them cleanly, never raise and never produce a report."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from adi import demo
from adi.__main__ import EXIT_REFUSED, main
from adi.reports import ReportOptions, ReportRefused, excel_report, pdf_report, verify_excel_result, verify_pdf_report
from adi.reports.common import dec
from adi.tests.support import NoNetworkTestCase
from excel_reconciliation.reconcile import canonical_digest


def failed(v):
    return sorted(c.id for c in v.checks if not c.ok)


def redigest(r):
    r.pop("content_digest", None)
    r["content_digest"] = canonical_digest(r)
    return r


def walk(obj, path=()):
    """Every path in a JSON-like value; lists contribute their first element (every element has the same shape, and the sweep stays bounded)."""
    yield path
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:1]):
            yield from walk(v, path + (i,))


def mutate(obj, path, how):
    out = copy.deepcopy(obj)
    parent = out
    for k in path[:-1]:
        parent = parent[k]
    if how == "delete":
        del parent[path[-1]]
    else:
        parent[path[-1]] = {"null": None, "nan": "NaN", "string": "x", "list": [], "object": {}}[how]
    return out


MUTATIONS = ("delete", "null", "nan", "string", "list", "object")


class FiniteNumberTests(unittest.TestCase):
    def test_non_finite_values_are_not_numbers(self):
        for bad in ("NaN", "nan", "Infinity", "-Infinity", "sNaN", None, "", "abc", [], {}):
            self.assertIsNone(dec(bad), repr(bad))
        self.assertEqual(str(dec("30.250")), "30.250")


class ExcelMalformedInputTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.blobs = demo.excel_demo_result()

    def test_every_single_field_mutation_is_refused_cleanly(self):
        """Delete / null / NaN / wrong type at every path: either a clean refusal or (for a no-op) a report. Any other exception is a defect."""
        unexpected, produced = [], []
        for path in walk(self.result):
            if not path:
                continue
            for how in MUTATIONS:
                try:
                    changed = mutate(self.result, path, how)
                except (KeyError, IndexError, TypeError):
                    continue
                if changed == self.result:
                    continue
                try:
                    excel_report(changed, ReportOptions())
                    produced.append((how, path))
                except ReportRefused:
                    pass
                except Exception as exc:                       # noqa: BLE001 - the point of the test
                    unexpected.append((how, "/".join(map(str, path)), type(exc).__name__))
        self.assertEqual(unexpected, [])
        self.assertEqual(produced, [], "a changed result must never produce a report (the content digest covers it)")

    def test_non_numeric_amounts_with_a_valid_digest_fail_the_arithmetic(self):
        """An attacker or a bug that recomputes the digest still cannot smuggle NaN into a report."""
        for bad in ("NaN", "Infinity", "-Infinity"):
            r = copy.deepcopy(self.result)
            for f in r["findings"]:
                if f.get("difference"):
                    f["difference"]["value"] = bad
                    break
            redigest(r)
            v = verify_excel_result(r)
            self.assertIn("DIFFERENCE_ARITHMETIC", failed(v), bad)
            self.assertEqual(v.status, "FAIL")
            with self.assertRaises(ReportRefused):
                excel_report(r)

    def test_a_result_that_is_not_an_object_is_refused(self):
        for bad in ([], None, "text", 12, [self.result]):
            v = verify_excel_result(bad)
            self.assertEqual(failed(v), ["COMPLETENESS_KEYS"])
            with self.assertRaises(ReportRefused):
                excel_report(bad)

    def test_unreadable_structure_is_named_in_the_failure(self):
        r = copy.deepcopy(self.result)
        r["documents"]["a"] = None
        v = verify_excel_result(redigest(r))
        self.assertIn("STRUCTURE_READABLE", failed(v))
        self.assertNotIn("None", " ".join(c.detail for c in v.checks if not c.ok), "the failure names the error type, never the content")


class PdfMalformedInputTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = demo.pdf_demo_report()

    def test_every_single_field_mutation_is_refused_cleanly(self):
        unexpected = []
        for path in walk(self.report):
            if not path:
                continue
            for how in MUTATIONS:
                try:
                    changed = mutate(self.report, path, how)
                except (KeyError, IndexError, TypeError):
                    continue
                if changed == self.report:
                    continue
                try:
                    pdf_report(changed, ReportOptions())
                except ReportRefused:
                    pass
                except Exception as exc:                       # noqa: BLE001
                    unexpected.append((how, "/".join(map(str, path)), type(exc).__name__))
        self.assertEqual(unexpected, [])

    def test_a_report_that_is_not_an_object_is_refused(self):
        for bad in ([], None, "text", 12):
            self.assertEqual(failed(verify_pdf_report(bad)), ["COMPLETENESS_KEYS"])
            with self.assertRaises(ReportRefused):
                pdf_report(bad)

    def test_a_deterministic_block_change_is_caught_by_the_digest(self):
        r = copy.deepcopy(self.report)
        r["deterministic"]["comparison"]["overall_assessment"]["human_review_needed"] = False
        self.assertIn("CONTENT_DIGEST", failed(verify_pdf_report(r)))


class CliMalformedInputTests(NoNetworkTestCase):
    def test_cli_refuses_a_malformed_result_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"schema": "xl-reconciliation-result/0.1", "findings": 5}), encoding="utf-8")
            code = main(["preview", "excel", "--result", str(p), "--data-class", "synthetic"])
        self.assertEqual(code, EXIT_REFUSED)


if __name__ == "__main__":
    unittest.main()
