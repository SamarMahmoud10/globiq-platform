"""SYNTHETIC inputs for the demonstration, the smoke test and the regression tests. Nothing here reads a real workbook or document.

`excel_reference_shaped_workbooks()` builds two small workbooks shaped like the case observed by hand (many identical items, a few quantity differences, a few amount differences) so the
whole chain can be exercised without confidential files. The numbers in the report come from the engine run on these workbooks; none of them is written into a message template.
"""
import json
from decimal import Decimal
from pathlib import Path

from excel_reconciliation.pipeline import run_reconciliation
from excel_reconciliation.xlsx_writer import Sheet, build_xlsx

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CURRENCY = "KWD"                      # a declared test currency with three decimals, to exercise exact decimal handling

ITEMS = 101
QTY_DIFF = {3: Decimal("2"), 4: Decimal("-1")}                              # received quantity, B - A
AMOUNT_DIFF = {5: Decimal("30.250"), 6: Decimal("21.750")}                  # PO amount, B - A (gross 52.000)
HEADERS = ("Item Code", "Item Name", "PO Qty", "Received Qty", "PO Amount")


def _sheet(name, side):
    sh = Sheet(name)
    for c, h in enumerate(HEADERS, 1):
        sh.set(1, c, h)
    for i in range(1, ITEMS + 1):
        qty = Decimal(10 + i % 7)
        received = qty + (QTY_DIFF.get(i, Decimal(0)) if side == "b" else Decimal(0))
        amount = qty * Decimal("1.250") + (AMOUNT_DIFF.get(i, Decimal(0)) if side == "b" else Decimal(0))
        row = i + 1
        sh.set(row, 1, "REG-%04d" % i)
        sh.set(row, 2, "Synthetic item %d" % i)
        sh.set(row, 3, qty)
        sh.set(row, 4, received)
        sh.set(row, 5, amount)
    return sh


def _mapping(role):
    cols = {"A": {"role": "ITEM_CODE"}, "B": {"role": "DESCRIPTION"}, "C": {"role": "PO_QUANTITY"}, "D": {"role": "RECEIVED_QUANTITY"}, "E": {"role": "PO_AMOUNT"}}
    return {"sheet": "Data", "mapping_confirmed": True, "date_order": None, "currency": CURRENCY, "unit_of_measure": None,
            "identity": {"organization_label": "Synthetic test company", "role": role}, "columns": cols}


def excel_reference_shaped_workbooks():
    """-> (blobs, names, mapping): two deterministic synthetic workbooks, their file labels and the tester's confirmations."""
    blobs = {"a": build_xlsx([_sheet("Data", "a")]), "b": build_xlsx([_sheet("Data", "b")])}
    names = {"a": "SYNTHETIC-REG-A.xlsx", "b": "SYNTHETIC-REG-B.xlsx"}
    return blobs, names, {"a": _mapping("BUYER"), "b": _mapping("SUPPLIER")}


def excel_demo_result():
    """Runs the EXISTING engine on the synthetic pair. -> (result, blobs)."""
    blobs, names, mapping = excel_reference_shaped_workbooks()
    result, _snaps = run_reconciliation(blobs, names, mapping)
    return result, blobs


def pdf_demo_report():
    """A report.json produced by the existing Local Document Agent from two bundled SYNTHETIC PDFs (invoice inv_base vs packing slip ps_short9)."""
    return json.loads((FIXTURES / "pdf_report_synthetic.json").read_text(encoding="utf-8"))


PDF_FIXTURES = {"mismatch": "pdf_report_synthetic.json", "matched": "pdf_report_matched.json", "refused_document": "pdf_report_refused_document.json",
                "unsupported_pair": "pdf_report_unsupported_pair.json"}


def pdf_fixture(name):
    """Real Local Document Agent report.json files built from bundled SYNTHETIC PDFs: a mismatch, a clean match, a refused document and an unsupported pair."""
    return json.loads((FIXTURES / PDF_FIXTURES[name]).read_text(encoding="utf-8"))
