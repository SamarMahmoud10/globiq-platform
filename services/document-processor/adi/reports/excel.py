"""Excel Financial Reconciliation: deterministic verification of an `xl-reconciliation-result/0.1` and the WhatsApp report built from it.

`verify_excel_result` re-derives every number the report will state from the findings themselves (exact decimals) and compares it with what the engine reported. It is independent of
any future LLM step, of the engine's summary code and of the report formatter. A failed check means NO report is produced. Open items (ambiguous, not comparable, requires review,
undeclared currency, fields not compared) do not fail verification; they are listed and stated in the report.

Wording rule: everything here is a RECORDED difference between two workbooks. It is never called a loss, a claim or a settlement.
"""
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from ..privacy import OpaqueRefs, single_line
from .common import (MALFORMED, STATUS_FAIL, Check, FindingLine, Layout, ReportBundle, Segment, ReportOptions, ReportRefused, Verification, build_text, dec, fill, fmt_amount, fmt_quantity,
                     assert_no_placeholders)

RESULT_SCHEMA = "xl-reconciliation-result/0.1"
REQUIRED_KEYS = ("schema", "engine", "authority", "direction", "documents", "summary", "financial_summary", "coverage", "findings", "comparisons", "matched_items", "limitations",
                 "evidence_self_check", "content_digest")
FINDING_KEYS = ("finding_id", "category", "status", "rule_id", "item", "values", "measure", "explanations")
FINANCIAL_RULES = ("XR-AMT-PO", "XR-AMT-RECEIVED", "XR-AMT-OUTSTANDING")
OPEN_STATUSES = ("AMBIGUOUS", "NOT_COMPARABLE", "REQUIRES_REVIEW")
FINDING_ID_RE = re.compile(r"^XF-(\d{4,6})$")
CATEGORY_ORDER = ("FINANCIAL_DIFFERENCE", "QUANTITY_MISMATCH", "OUTSTANDING_DIFFERENCE", "MISSING_ITEM", "DUPLICATE_ITEM", "RETURN_EXCEPTION", "CALCULATION_CHECK", "DATA_QUALITY")


@dataclass(frozen=True)
class ManualFigure:
    """A figure a person reported by hand (for example from a manual calculation), to be COMPARED with the system's gross difference for one amount rule. It never changes a
    system figure: a difference is stated as unresolved, in the report, until a person resolves it."""
    rule_id: str
    amount: Decimal


def manual_comparison(result, manual):
    """-> dict with the exact comparison, or None when the figure cannot be compared (no such compared field, or no single declared currency)."""
    fs = result["financial_summary"]
    if fs["state"] != "SHOWN":
        return None
    for x in fs.get("fields", []):
        if x["rule_id"] == manual.rule_id and x.get("compared"):
            gross = dec(x["positive_total"]) + abs(dec(x["negative_total"]))
            return {"rule_id": x["rule_id"], "currency": fs.get("currency"), "system": gross, "manual": manual.amount, "difference": manual.amount - gross, "agrees": manual.amount == gross}
    return None


# ------------------------------------------------------------------------------------------------------------------------------------ verification
def _canonical_digest(obj):
    from excel_reconciliation.reconcile import canonical_digest      # the engine's own definition, read-only reuse
    return canonical_digest(obj)


def rule_totals(findings, rule_id):
    """-> (positive total, negative total, positive count, negative count) of the recorded differences (B - A) of one amount rule, recomputed exactly from the findings."""
    rows = [_diff_of(f) for f in findings if f["status"] == "MISMATCH" and f["rule_id"] == rule_id and _diff_of(f) is not None]
    return (sum((d for d in rows if d > 0), Decimal(0)), sum((d for d in rows if d < 0), Decimal(0)), sum(d > 0 for d in rows), sum(d < 0 for d in rows))


def totals_agree(findings, field):
    """True when the reported per-rule totals and counts equal the totals recomputed from the findings."""
    pos, neg, pn, nn = rule_totals(findings, field["rule_id"])
    return dec(field["positive_total"]) == pos and dec(field["negative_total"]) == neg and field["positive_count"] == pn and field["negative_count"] == nn


def _diff_of(f):
    d = f.get("difference") or {}
    return dec(d.get("value")) if d.get("value") is not None else None


def verify_excel_result(result, blobs=None):
    """-> Verification. `blobs` ({'a': bytes, 'b': bytes}) additionally re-checks every evidence cell against the workbooks themselves.
    A result that is not shaped like `xl-reconciliation-result/0.1` (a missing or mistyped field, a non-numeric amount) fails the STRUCTURE_READABLE check: it never raises."""
    v = Verification()
    try:
        _verify_excel_result(v, result, blobs)
    except MALFORMED as exc:
        v.add("STRUCTURE_READABLE", False, "the result could not be read as %s (%s)" % (RESULT_SCHEMA, type(exc).__name__))
    return v


def _verify_excel_result(v, result, blobs):
    if not isinstance(result, dict):
        v.add("COMPLETENESS_KEYS", False, "the result is not a JSON object")
        return
    missing = [k for k in REQUIRED_KEYS if k not in result]
    v.add("COMPLETENESS_KEYS", not missing, "missing: %s" % ", ".join(missing) if missing else "")
    if missing:
        return
    findings = result["findings"]
    bad = [f.get("finding_id", "?") for f in findings if any(k not in f for k in FINDING_KEYS)]
    v.add("COMPLETENESS_FINDINGS", not bad, "incomplete findings: %s" % ", ".join(map(str, bad[:5])) if bad else "")
    v.add("SCHEMA", result["schema"] == RESULT_SCHEMA, result["schema"])
    v.add("NO_LLM", result["engine"].get("llm_used") is False, "the result was produced without an LLM")
    v.add("AUTHORITY_NON_AUTHORITATIVE", result["authority"].get("approval") == "NONE" and result["authority"].get("settlement") == "NONE", "result grants no approval or settlement")
    without = {k: val for k, val in result.items() if k != "content_digest"}
    v.add("CONTENT_DIGEST", _canonical_digest(without) == result["content_digest"], "recomputed from the result body")
    ids = [f.get("finding_id", "") for f in findings]
    numbers = [int(m.group(1)) for m in (FINDING_ID_RE.match(i) for i in ids) if m]
    v.add("FINDING_IDS", len(numbers) == len(ids) and numbers == list(range(1, len(ids) + 1)), "unique and sequential")
    if bad:
        return

    # headline counts, recomputed from the findings
    s, h = result["summary"], result["summary"]["headline"]
    cat = {}
    for f in findings:
        cat[f["category"]] = cat.get(f["category"], 0) + 1
    mism = [f for f in findings if f["status"] == "MISMATCH"]
    exp = {"total_discrepancies": len(findings),
           "quantity_discrepancies": sum(1 for f in mism if (f["measure"] or {}).get("kind") == "QUANTITY" and f["category"] != "RETURN_EXCEPTION"),
           "monetary_discrepancies": sum(1 for f in mism if (f["measure"] or {}).get("kind") in ("UNIT_PRICE", "MONETARY_AMOUNT")),
           "missing_or_duplicate_items": cat.get("MISSING_ITEM", 0) + cat.get("DUPLICATE_ITEM", 0),
           "returns_or_exceptions": cat.get("RETURN_EXCEPTION", 0) + cat.get("CALCULATION_CHECK", 0),
           "unresolved_cases": sum(1 for f in findings if f["status"] in ("AMBIGUOUS", "NOT_COMPARABLE") or f["category"] == "DATA_QUALITY")}
    diff = {k: (h.get(k), n) for k, n in exp.items() if h.get(k) != n}
    v.add("COUNTS_MATCH_FINDINGS", not diff, "; ".join("%s reported %s, recomputed %s" % (k, a, b) for k, (a, b) in diff.items()))
    v.add("CATEGORY_COUNTS", all(s["findings_by_category"].get(c, 0) == n for c, n in cat.items()) and sum(s["findings_by_category"].values()) == len(findings), "")
    v.add("MATCHED_RECORDS", len(result["matched_items"]) == s["items"]["fully_matched_items"], "%d listed, %s reported" % (len(result["matched_items"]), s["items"]["fully_matched_items"]))
    matched_keys = {m["item_key"] for m in result["matched_items"]}
    finding_keys = {(f["item"] or {}).get("key") for f in findings if f["status"] in ("MISMATCH", "AMBIGUOUS", "NOT_COMPARABLE")}
    v.add("MATCHED_NOT_IN_FINDINGS", not (matched_keys & finding_keys), "an item cannot be both fully matched and a mismatch")

    # exact arithmetic: B - A for every finding that carries a difference
    checked, wrong = 0, []
    for f in findings:
        d = f.get("difference")
        if not d:
            continue
        a, b = (f["values"].get(k) or {} for k in ("a", "b"))
        if a.get("state") == "VALUE" and b.get("state") == "VALUE" and dec(a.get("normalized")) is not None and dec(b.get("normalized")) is not None:
            checked += 1
            exact = dec(b["normalized"]) - dec(a["normalized"])
            if exact != dec(d.get("value")) or exact != dec(d.get("signed")) or d.get("direction") != "B_MINUS_A":
                wrong.append(f["finding_id"])
    v.add("DIFFERENCE_ARITHMETIC", not wrong, "%d differences recomputed exactly (B - A)%s" % (checked, "; wrong: " + ", ".join(wrong[:5]) if wrong else ""))

    # currency
    fs = result["financial_summary"]
    docs = result["documents"]
    ca, cb = (docs[k]["currency"]["code"] for k in ("a", "b"))
    declared = ca if ca and ca == cb else None
    if fs["state"] == "SHOWN":
        v.add("CURRENCY_CONSISTENT", bool(declared) and fs.get("currency") == declared, "totals shown only for one declared currency (%s)" % (declared or "none"))
        stray = [f["finding_id"] for f in mism if (f["measure"] or {}).get("kind") in ("UNIT_PRICE", "MONETARY_AMOUNT") and (f["measure"] or {}).get("currency") not in (declared, None)]
        v.add("CURRENCY_ON_FINDINGS", not stray, "findings with another currency: %s" % ", ".join(stray[:5]) if stray else "")
    else:
        v.add("CURRENCY_CONSISTENT", not declared, "totals are withheld (%s), which is consistent only when no single currency is declared" % fs.get("reason"))
        v.add("NO_TOTALS_WHEN_WITHHELD", not fs.get("fields"), "no totals are reported without one declared currency")

    # financial totals, recomputed per rule
    bad_tot = []
    for x in fs.get("fields", []):
        if not x.get("compared"):
            if x.get("positive_total") is not None or x.get("negative_total") is not None:
                bad_tot.append(x["rule_id"])
            continue
        if not totals_agree(findings, x):
            bad_tot.append(x["rule_id"])
    v.add("FINANCIAL_TOTALS", not bad_tot, "per-field positive and negative totals recomputed from the findings" + ("; wrong: " + ", ".join(bad_tot) if bad_tot else ""))

    # evidence
    ev = result["evidence_self_check"]
    v.add("EVIDENCE_SELF_CHECK", ev.get("checked", 0) > 0 and ev.get("verified") == ev.get("checked") and not ev.get("failed") and all(ev.get("digest_ok", {}).values()) and bool(ev.get("digest_ok")),
          "%s of %s references verified by the engine's independent re-parse" % (ev.get("verified"), ev.get("checked")))
    no_ev = [f["finding_id"] for f in mism if not ((f.get("evidence") or {}).get("primary"))]
    v.add("EVIDENCE_PRESENT", not no_ev, "every mismatch carries primary evidence cells" + ("; none for: " + ", ".join(no_ev[:5]) if no_ev else ""))
    if blobs is not None:
        from excel_reconciliation.evidence import verify_refs
        chk = verify_refs(result, blobs)
        v.add("EVIDENCE_RECHECK_FROM_FILES", chk["checked"] > 0 and chk["verified"] == chk["checked"] and not chk["failed"] and all(chk["digest_ok"].values()),
              "%s of %s references re-verified against the workbook bytes" % (chk["verified"], chk["checked"]))

    # open items (reported, not failures)
    for f in findings:
        if f["status"] in OPEN_STATUSES or f["category"] == "DATA_QUALITY":
            v.unresolved.append({"code": f["status"] if f["status"] in OPEN_STATUSES else "DATA_QUALITY", "finding_id": f["finding_id"], "rule_id": f["rule_id"]})
    if fs["state"] != "SHOWN":
        v.unresolved.append({"code": "CURRENCY_" + str(fs.get("reason")), "finding_id": "", "rule_id": ""})
    for x in fs.get("fields", []):
        if not x.get("compared"):
            v.notes.append({"code": "FIELD_NOT_COMPARED", "rule_id": x["rule_id"]})      # scope note: the report says so; it is not a case awaiting review


# ------------------------------------------------------------------------------------------------------------------------------------ report text
LABELS = {
    "en": {
        "title": "*Globiq | Excel Reconciliation*",
        "disclaimer": "Local test result. Not an approval, a settlement or a confirmed financial loss.",
        "data_synthetic": "Data: synthetic test data",
        "data_authorized": "Data: authorized by the operator for this message",
        "items": "*Items*: {{matched}} fully matched",
        "only_a": "{{n}} only in A", "only_b": "{{n}} only in B",
        "disc_head": "*Recorded discrepancies*: {{n}}",
        "quantity": "- Quantity: {{n}}", "monetary": "- Monetary: {{n}}", "missing": "- Missing or duplicate items: {{n}}", "returns": "- Returns or exceptions: {{n}}",
        "amounts_head": "*Recorded amount differences* (B - A, {{ccy}})",
        "amount": "- {{label}}: {{pos}} ({{pos_n}}) / {{neg}} ({{neg_n}}); gross {{gross}}",
        "not_compared": "- Not compared: {{labels}}",
        "manual_agrees": "*Manual figure* ({{label}}): {{manual}} {{ccy}} agrees with the system figure.",
        "manual_differs": "*Manual figure* ({{label}}): {{manual}} {{ccy}} vs system {{system}} {{ccy}}; difference {{diff}} {{ccy}} UNRESOLVED. The system figure is unchanged.",
        "withheld": "*Amounts withheld*: {{reason}}",
        "withheld_unresolved": "no single declared currency", "withheld_differ": "the two workbooks declare different currencies",
        "nonloss": "Recorded differences between the two workbooks, not confirmed shortages or losses. Positive and negative are not netted.",
        "open": "*Open for review*: {{n}}",
        "none_open": "*Open for review*: none",
        "more": "+{{n}} more in the full report",
        "verify": "Verification: {{status}} ({{ok}}/{{total}} checks; evidence {{ev}})",
        "ref": "Ref {{ref}}",
        "status": {"PASS": "PASS", "PASS_WITH_OPEN_ITEMS": "PASS, open items", "FAIL": "FAIL"},
        "field": {"XR-AMT-PO": "PO amount", "XR-AMT-RECEIVED": "Received amount", "XR-AMT-OUTSTANDING": "Outstanding amount"},
        "cat": {"MISSING_ITEM": "Missing", "DUPLICATE_ITEM": "Duplicate", "QUANTITY_MISMATCH": "Qty", "FINANCIAL_DIFFERENCE": "Amount", "OUTSTANDING_DIFFERENCE": "Outstanding",
                "RETURN_EXCEPTION": "Return", "CALCULATION_CHECK": "Calc", "DATA_QUALITY": "Data"},
        "line_value": "{{id}} {{cat}} {{item}}: A {{a}} | B {{b}} | {{d}}", "line_only": "{{id}} {{cat}} {{item}}: only in {{side}}", "line_plain": "{{id}} {{cat}} {{item}}: {{status}}",
    },
    "ar": {
        "title": "*Globiq | مطابقة ملفات Excel*",
        "disclaimer": "نتيجة اختبار محلية، وليست اعتمادًا أو تسوية أو خسارة مالية مؤكدة.",
        "data_synthetic": "البيانات: بيانات اختبار تجريبية",
        "data_authorized": "البيانات: مصرّح بإرسالها من المشغّل",
        "items": "*الأصناف*: {{matched}} مطابق بالكامل",
        "only_a": "{{n}} فقط في الملف A", "only_b": "{{n}} فقط في الملف B",
        "disc_head": "*الفروقات المسجّلة*: {{n}}",
        "quantity": "- الكمية: {{n}}", "monetary": "- القيمة المالية: {{n}}", "missing": "- أصناف ناقصة أو مكررة: {{n}}", "returns": "- مرتجعات أو استثناءات: {{n}}",
        "amounts_head": "*فروقات المبالغ المسجّلة* (B - A، {{ccy}})",
        "amount": "- {{label}}: {{pos}} ({{pos_n}}) / {{neg}} ({{neg_n}}) ؛ الإجمالي المطلق {{gross}}",
        "not_compared": "- لم تتم مقارنته: {{labels}}",
        "manual_agrees": "*الرقم اليدوي* ({{label}}): {{manual}} {{ccy}} يطابق رقم النظام.",
        "manual_differs": "*الرقم اليدوي* ({{label}}): {{manual}} {{ccy}} مقابل رقم النظام {{system}} {{ccy}}؛ الفرق {{diff}} {{ccy}} غير محسوم. رقم النظام لم يتغير.",
        "withheld": "*تم حجب المبالغ*: {{reason}}",
        "withheld_unresolved": "لا توجد عملة واحدة معلنة", "withheld_differ": "الملفان يعلنان عملتين مختلفتين",
        "nonloss": "فروقات مسجّلة بين الملفين وليست نقصًا مؤكدًا أو خسائر مؤكدة. لا يتم جمع الفروقات الموجبة والسالبة معًا.",
        "open": "*بحاجة إلى مراجعة*: {{n}}",
        "none_open": "*بحاجة إلى مراجعة*: لا يوجد",
        "more": "+{{n}} إضافية في التقرير الكامل",
        "verify": "التحقق: {{status}} ({{ok}}/{{total}} فحصًا؛ الأدلة {{ev}})",
        "ref": "المرجع {{ref}}",
        "status": {"PASS": "ناجح", "PASS_WITH_OPEN_ITEMS": "ناجح مع بنود مفتوحة", "FAIL": "فاشل"},
        "field": {"XR-AMT-PO": "مبلغ أمر الشراء", "XR-AMT-RECEIVED": "المبلغ المستلم", "XR-AMT-OUTSTANDING": "المبلغ المتبقي"},
        "cat": {"MISSING_ITEM": "ناقص", "DUPLICATE_ITEM": "مكرر", "QUANTITY_MISMATCH": "كمية", "FINANCIAL_DIFFERENCE": "مبلغ", "OUTSTANDING_DIFFERENCE": "متبقي",
                "RETURN_EXCEPTION": "مرتجع", "CALCULATION_CHECK": "حساب", "DATA_QUALITY": "بيانات"},
        "line_value": "{{id}} {{cat}} {{item}}: A {{a}} | B {{b}} | {{d}}", "line_only": "{{id}} {{cat}} {{item}}: فقط في {{side}}", "line_plain": "{{id}} {{cat}} {{item}}: {{status}}",
    },
}


def excel_facts(result, verification):
    """Everything the report may state, taken from the verified result. Nothing else reaches the text."""
    s, h, fs = result["summary"], result["summary"]["headline"], result["financial_summary"]
    ccy = fs.get("currency") if fs["state"] == "SHOWN" else None
    fields = []
    for x in fs.get("fields", []):
        if x.get("compared"):
            pos, neg = dec(x["positive_total"]), dec(x["negative_total"])
            fields.append({"rule_id": x["rule_id"], "compared": True, "positive": pos, "negative": neg, "positive_n": x["positive_count"], "negative_n": x["negative_count"], "gross": pos + abs(neg)})
        else:
            fields.append({"rule_id": x["rule_id"], "compared": False})
    ev = result["evidence_self_check"]
    return {"matched": s["items"]["fully_matched_items"], "only_a": s["items"]["only_in_a"], "only_b": s["items"]["only_in_b"], "headline": dict(h), "currency": ccy,
            "financial_state": fs["state"], "financial_reason": fs.get("reason"), "fields": fields, "open_count": len(verification.unresolved),
            "evidence": "%s/%s" % (ev["verified"], ev["checked"]), "digest": result["content_digest"]}


def _finding_candidates(result):
    """Mismatches first (money, quantity), by size; then other findings in id order."""
    rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    return sorted(result["findings"], key=lambda f: (f["status"] != "MISMATCH", rank.get(f["category"], 99), -abs(_diff_of(f) or Decimal(0)), f["finding_id"]))


def _finding_line(f, L, opts, refs, ccy):
    item = (f.get("item") or {}).get("key") or "-"
    item = refs.ref("item", item) if refs is not None else single_line(item, 30)
    cat = L["cat"].get(f["category"], f["category"])
    d = f.get("difference")
    a, b = (f["values"].get(k) or {} for k in ("a", "b"))
    if d and a.get("state") == "VALUE" and b.get("state") == "VALUE":
        if (f["measure"] or {}).get("kind") in ("UNIT_PRICE", "MONETARY_AMOUNT"):
            fa, fb, fd = fmt_amount(a["normalized"], ccy), fmt_amount(b["normalized"], ccy), fmt_amount(d["value"], ccy, True)
        else:
            fa, fb, fd = fmt_quantity(a["normalized"]), fmt_quantity(b["normalized"]), fmt_quantity(d["value"], True)
        return fill(L["line_value"], id=f["finding_id"], cat=cat, item=item, a=fa, b=fb, d=fd)
    if f["status"] == "MISSING":
        side = ((f.get("item") or {}).get("present_in") or "").upper() or "?"
        return fill(L["line_only"], id=f["finding_id"], cat=cat, item=item, side=side)
    return fill(L["line_plain"], id=f["finding_id"], cat=cat, item=item, status=f["status"])


def excel_layout(result, verification, options, manual=None):
    """-> (Layout, facts, refs): every statement of the report as an identified segment. `format_excel_whatsapp` renders it in the canonical order."""
    L = LABELS[options.language]
    facts = excel_facts(result, verification)
    refs = OpaqueRefs() if options.opaque_refs else None
    h, ccy = facts["headline"], facts["currency"]
    frame = [L["title"], L["disclaimer"], L["data_synthetic"] if options.data_class == "synthetic" else L["data_authorized"], ""]
    segs = []
    items = [fill(L["items"], matched=facts["matched"])]
    for key, n in (("only_a", facts["only_a"]), ("only_b", facts["only_b"])):
        if n:
            items.append(fill(L[key], n=n))
    segs.append(Segment("items", (" | ".join(items),)))
    segs.append(Segment("discrepancies", (fill(L["disc_head"], n=h["total_discrepancies"]),)))
    for sid, key, n in (("count_quantity", "quantity", h["quantity_discrepancies"]), ("count_monetary", "monetary", h["monetary_discrepancies"]),
                        ("count_missing", "missing", h["missing_or_duplicate_items"]), ("count_returns", "returns", h["returns_or_exceptions"])):
        if n:
            segs.append(Segment(sid, (fill(L[key], n=n),)))
    if facts["financial_state"] == "SHOWN":
        shown = [x for x in facts["fields"] if x["compared"]]
        if shown:
            lines = [fill(L["amounts_head"], ccy=ccy)]
            for x in shown:
                lines.append(fill(L["amount"], label=L["field"][x["rule_id"]], pos=fmt_amount(x["positive"], ccy, True), pos_n=x["positive_n"], neg=fmt_amount(x["negative"], ccy),
                                  neg_n=x["negative_n"], gross=fmt_amount(x["gross"], ccy)))
            segs.append(Segment("amounts", tuple(lines)))
        skipped = [L["field"][x["rule_id"]] for x in facts["fields"] if not x["compared"]]
        if skipped:
            segs.append(Segment("not_compared", (fill(L["not_compared"], labels=("، " if options.language == "ar" else ", ").join(skipped)),)))
        cmp_ = manual_comparison(result, manual) if manual else None
        if cmp_:
            ccy_ = cmp_["currency"]
            args = dict(label=L["field"][cmp_["rule_id"]], manual=fmt_amount(cmp_["manual"], ccy_), ccy=ccy_)
            segs.append(Segment("manual_figure", (fill(L["manual_agrees"], **args) if cmp_["agrees"] else
                                                  fill(L["manual_differs"], system=fmt_amount(cmp_["system"], ccy_), diff=fmt_amount(cmp_["difference"], ccy_, True), **args),)))
    else:
        segs.append(Segment("amounts_withheld", (fill(L["withheld"], reason=L["withheld_differ"] if facts["financial_reason"] == "CURRENCIES_DIFFER" else L["withheld_unresolved"]),)))
    segs.append(Segment("non_loss_notice", (L["nonloss"],)))
    segs.append(Segment("open_items", (fill(L["open"], n=facts["open_count"]) if facts["open_count"] else L["none_open"],)))
    tail = [fill(L["verify"], status=L["status"][verification.status], ok=verification.passed_count, total=len(verification.checks), ev=facts["evidence"]), fill(L["ref"], ref=facts["digest"][:12])]
    pool, hidden_base = [], 0
    if options.detail_level == "detailed":
        cands = _finding_candidates(result)
        pool = [FindingLine(f["finding_id"], _finding_line(f, L, options, refs, ccy)) for f in cands[: options.max_findings]]
        hidden_base = max(0, len(cands) - len(pool))
    facts["findings_shown"] = len(pool)
    return Layout(frame, segs, pool, hidden_base, tail, lambda n: fill(L["more"], n=n), options.max_chars), facts, refs


def format_excel_whatsapp(result, verification, options, manual=None):
    layout, facts, refs = excel_layout(result, verification, options, manual)
    text, _hidden = layout.compose()
    assert_no_placeholders(text)
    return text, facts, refs


def excel_report(result, options=None, blobs=None, manual=None):
    """Existing agent result -> deterministic verification -> report. Raises ReportRefused when verification fails.
    `manual` (ManualFigure) adds a comparison with a hand-reported figure: an unresolved difference is listed as an open item and stated in the report; the system figure is never changed."""
    options = options or ReportOptions()
    verification = verify_excel_result(result, blobs)
    if manual is not None and verification.status != STATUS_FAIL:
        cmp_ = manual_comparison(result, manual)
        verification.add("MANUAL_FIGURE_COMPARABLE", cmp_ is not None, "the manual figure names an amount rule that was compared, in one declared currency")
        if cmp_ and not cmp_["agrees"]:
            verification.unresolved.append({"code": "MANUAL_FIGURE_DIFFERENCE", "finding_id": "", "rule_id": manual.rule_id})
    if verification.status == STATUS_FAIL:
        raise ReportRefused(verification)
    try:
        layout, facts, refs = excel_layout(result, verification, options, manual)
        text, _hidden = layout.compose()
        assert_no_placeholders(text)
    except MALFORMED as exc:                    # verified, yet a field the formatter needs is unreadable: refuse rather than send a partial report
        verification.add("REPORT_BUILDABLE", False, "the report could not be built from this result (%s)" % type(exc).__name__)
        raise ReportRefused(verification)
    return ReportBundle("excel_reconciliation", verification, text, facts, options, local_refs=refs, layout=layout)
