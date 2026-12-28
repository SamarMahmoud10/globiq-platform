"""PDF Document Comparison: deterministic verification of a Local Document Agent `report.json` (`local-agent-report/1`) and the WhatsApp report built from it.

The comparison engine (Stage 08) and the report writer stay untouched; this module only reads their structured output. Statements it makes are limited to counts, outcome
categories, rule/reason codes and (detailed level only) the compared values. The relationship between the two PDFs is always described as DECLARED, never verified, and the
result as machine advice, never an approval or a compliance finding.
"""
import hashlib
import json
import re
from decimal import Decimal

from ..privacy import OpaqueRefs, single_line
from .common import (MALFORMED, STATUS_FAIL, FindingLine, Layout, ReportBundle, Segment, ReportOptions, ReportRefused, Verification, assert_no_placeholders, build_text, dec, fill)

REPORT_SCHEMA = "local-agent-report/1"
COMPARISON_SCHEMA_NAME = "globiq.document_comparison"
OUTCOMES = ("MATCH", "MISMATCH", "MISSING_VALUE", "AMBIGUOUS", "NOT_COMPARABLE", "REQUIRES_REVIEW")
OPEN_OUTCOMES = ("MISSING_VALUE", "AMBIGUOUS", "NOT_COMPARABLE", "REQUIRES_REVIEW")
REQUIRED_KEYS = ("report_schema", "content_digest", "authority", "deterministic", "run", "limitations")
GOOD_EVIDENCE = ("location_verified", "not_required")
CATEGORIES = ("matched_within_checked_scope", "potential_mismatch", "insufficient_data", "not_comparable")
C_MATCHED, C_POTENTIAL_MISMATCH = CATEGORIES[0], CATEGORIES[1]


def _compared(report):
    """True only when the engine really compared the pair. A refused or unsupported pair still carries a `comparison` envelope (pair null, nothing compared): the run state decides."""
    state = ((report.get("run") or {}).get("comparison_state") or {}).get("state")
    return state == "compared" and bool((report.get("deterministic") or {}).get("comparison"))


def _refusal_codes(report):
    return [str(c) for c in (((report.get("run") or {}).get("comparison_state") or {}).get("refusal_codes") or [])] or ["NOT_COMPARED"]


def synthetic_attested(report):
    """True only when the Local Document Agent itself recorded that these documents were declared synthetic test documents."""
    request = (report.get("run") or {}).get("request") if isinstance(report.get("run"), dict) else None
    authority = report.get("authority")
    return isinstance(request, dict) and isinstance(authority, dict) and request.get("synthetic_attestation") is True and authority.get("synthetic_internal_only") is True


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def verify_pdf_report(report):
    """-> Verification. A report that is not shaped like `local-agent-report/1` fails the STRUCTURE_READABLE check: it never raises."""
    v = Verification()
    try:
        _verify_pdf_report(v, report)
    except MALFORMED as exc:
        v.add("STRUCTURE_READABLE", False, "the report could not be read as %s (%s)" % (REPORT_SCHEMA, type(exc).__name__))
    return v


def _verify_pdf_report(v, report):
    if not isinstance(report, dict):
        v.add("COMPLETENESS_KEYS", False, "the report is not a JSON object")
        return
    missing = [k for k in REQUIRED_KEYS if k not in report]
    v.add("COMPLETENESS_KEYS", not missing, "missing: %s" % ", ".join(missing) if missing else "")
    if missing:
        return
    det = report["deterministic"]
    v.add("SCHEMA", report["report_schema"] == REPORT_SCHEMA, report["report_schema"])
    v.add("CONTENT_DIGEST", hashlib.sha256(_canonical(det).encode("utf-8")).hexdigest() == report["content_digest"], "recomputed from the deterministic block")
    v.add("AUTHORITY_NON_AUTHORITATIVE", (report["authority"] or {}).get("granted_authority") == "NONE" and not (report["authority"] or {}).get("backend_record"),
          "the run grants no authority and is not a Backend record")
    docs = det.get("documents") or {}
    v.add("COMPLETENESS_DOCUMENTS", set(docs) == {"first", "second"} and all(docs[r].get("sha256") for r in docs), "both documents are identified by digest")
    comp = det.get("comparison")
    if not _compared(report):
        v.add("COMPARISON_PERFORMED", True, "no comparison was produced (state %s)" % (report["run"].get("comparison_state") or {}).get("state"))
        for code in _refusal_codes(report):
            v.unresolved.append({"code": "COMPARISON_" + code, "finding_id": "", "rule_id": ""})
        return
    v.add("COMPARISON_PERFORMED", True, "compared")
    schema = comp.get("schema") or {}
    v.add("COMPARISON_SCHEMA", isinstance(schema, dict) and schema.get("name") == COMPARISON_SCHEMA_NAME, "%s %s" % (schema.get("name"), schema.get("version")) if isinstance(schema, dict) else "")
    findings = comp.get("findings") or []
    ids = [f.get("finding_id") for f in findings]
    v.add("FINDING_IDS", all(ids) and len(set(ids)) == len(ids), "finding ids are present and unique")
    v.add("COMPLETENESS_FINDINGS", bool(findings) and all(f.get("outcome") in OUTCOMES and f.get("rule_id") and f.get("sides", {}).get("A") is not None and f["sides"].get("B") is not None for f in findings),
          "%d findings, each with a known outcome, a rule and both sides" % len(findings))
    oa = comp.get("overall_assessment") or {}
    counts = {o: sum(1 for f in findings if f.get("outcome") == o) for o in OUTCOMES}
    v.add("OUTCOME_COUNTS", oa.get("outcome_counts") == counts, "reported %s, recomputed %s" % (oa.get("outcome_counts"), counts))
    # the overall assessment must agree with the findings it summarises (the rules below are the engine's own, stated independently)
    cat, review = oa.get("result_category"), oa.get("human_review_needed")
    inconsistent = []
    if cat not in CATEGORIES:
        inconsistent.append("unknown result category")
    if any(f.get("result_category") == C_POTENTIAL_MISMATCH for f in findings) and cat != C_POTENTIAL_MISMATCH:
        inconsistent.append("a finding reports a potential mismatch but the overall category is not")
    if cat == C_MATCHED and counts["REQUIRES_REVIEW"]:
        inconsistent.append("matched although checks ask for review")
    if (cat != C_MATCHED or counts["AMBIGUOUS"] or counts["MISSING_VALUE"] or counts["REQUIRES_REVIEW"]) and review is not True:
        inconsistent.append("human review is not flagged although the result or its checks need it")
    v.add("ASSESSMENT_CONSISTENT", not inconsistent, "overall category and review flag agree with the findings" + ("; " + "; ".join(inconsistent) if inconsistent else ""))
    # a mismatch whose normalised values are equal is a contradiction in the result itself
    contradictions, soft = [], []
    for f in findings:
        a, b = f["sides"]["A"].get("present"), f["sides"]["B"].get("present")
        na, nb = (f.get("normalized") or {}).get("A"), (f.get("normalized") or {}).get("B")
        if f["outcome"] == "MISMATCH" and na is not None and nb is not None and _same(na, nb):
            contradictions.append(f["finding_id"])
        if f["outcome"] == "MATCH" and na is not None and nb is not None and not _same(na, nb):
            soft.append(f["finding_id"])
    v.add("OUTCOME_CONSISTENT_WITH_VALUES", not contradictions, "no mismatch with equal values" + ("; contradictions: " + ", ".join(contradictions[:5]) if contradictions else ""))
    for fid in soft:
        v.unresolved.append({"code": "MATCH_WITH_DIFFERENT_NORMALIZED_VALUES", "finding_id": fid, "rule_id": ""})
    # evidence references
    weak = []
    for f in findings:
        if f["outcome"] not in ("MATCH", "MISMATCH"):
            continue
        for k in ("A", "B"):
            s = f["sides"][k]
            if s.get("present") and (not s.get("evidence_id") or s.get("evidence_status") not in GOOD_EVIDENCE):
                weak.append("%s.%s" % (f["finding_id"], k))
    v.add("EVIDENCE_REFERENCES", not weak, "every compared value points at located evidence" + ("; weak: " + ", ".join(weak[:5]) if weak else ""))
    both = all((docs[r].get("processing_outcome") == "processed") for r in docs)
    v.add("DOCUMENTS_PROCESSED", both, "both documents finished the seven processing stages")
    if oa.get("status") != "compared":
        v.unresolved.append({"code": "ASSESSMENT_" + str(oa.get("status")), "finding_id": "", "rule_id": ""})
    for f in findings:
        if f["outcome"] in OPEN_OUTCOMES:
            v.unresolved.append({"code": f["outcome"], "finding_id": f["finding_id"], "rule_id": f["rule_id"]})
    for issue in comp.get("unresolved_issues") or []:
        v.unresolved.append({"code": str(issue.get("code")), "finding_id": "", "rule_id": str(issue.get("rule_id") or "")})
    limited = sum((comp.get("processing_quality") or {}).get(k, {}).get("compared_values_with_limited_trust", 0) for k in ("A", "B"))
    if limited:
        v.unresolved.append({"code": "VALUES_WITH_LIMITED_TRUST", "finding_id": "", "rule_id": ""})


def _same(a, b):
    da, db = dec(a), dec(b)
    return (da == db) if (da is not None and db is not None) else (str(a) == str(b))


LABELS = {
    "en": {
        "title": "*Globiq | Document Comparison*",
        "disclaimer": "Local test result, machine advice only. Not an approval or a compliance finding.",
        "data_synthetic": "Data: synthetic test data", "data_authorized": "Data: authorized by the operator for this message",
        "pair": "*Pair*: {{pair}} (relationship declared by the tester, not verified)",
        "result": "*Result*: {{category}}",
        "checks": "*Checks*: {{total}} | match {{match}} | mismatch {{mismatch}} | for review {{review}}",
        "reasons": "*Reasons*: {{reasons}}",
        "review": "Human review needed: {{yn}}", "yes": "yes", "no": "no",
        "not_compared": "*No comparison was produced*: {{codes}}",
        "open": "*Open items*: {{n}} ({{codes}})", "none_open": "*Open items*: none",
        "more": "+{{n}} more in the full report",
        "verify": "Verification: {{status}} ({{ok}}/{{total}} checks)", "ref": "Ref {{ref}}",
        "status": {"PASS": "PASS", "PASS_WITH_OPEN_ITEMS": "PASS, open items", "FAIL": "FAIL"},
        "category": {"matched_within_checked_scope": "matched within the checked scope", "potential_mismatch": "potential mismatch, needs human review",
                     "insufficient_data": "insufficient data", "not_comparable": "not comparable"},
        "line": "{{rule}} {{item}} ({{check}}): A {{a}} | B {{b}}",
        "none": "(none)", "withheld": "[text withheld]",
    },
    "ar": {
        "title": "*Globiq | مقارنة المستندات*",
        "disclaimer": "نتيجة اختبار محلية وتوصية آلية فقط، وليست اعتمادًا أو حكمًا بالامتثال.",
        "data_synthetic": "البيانات: بيانات اختبار تجريبية", "data_authorized": "البيانات: مصرّح بإرسالها من المشغّل",
        "pair": "*الزوج*: {{pair}} (العلاقة بين المستندين أعلنها المختبِر ولم يتم التحقق منها)",
        "result": "*النتيجة*: {{category}}",
        "checks": "*الفحوص*: {{total}} | مطابق {{match}} | غير مطابق {{mismatch}} | للمراجعة {{review}}",
        "reasons": "*الأسباب*: {{reasons}}",
        "review": "تلزم مراجعة بشرية: {{yn}}", "yes": "نعم", "no": "لا",
        "not_compared": "*لم تتم المقارنة*: {{codes}}",
        "open": "*بنود مفتوحة*: {{n}} ({{codes}})", "none_open": "*بنود مفتوحة*: لا يوجد",
        "more": "+{{n}} إضافية في التقرير الكامل",
        "verify": "التحقق: {{status}} ({{ok}}/{{total}} فحصًا)", "ref": "المرجع {{ref}}",
        "status": {"PASS": "ناجح", "PASS_WITH_OPEN_ITEMS": "ناجح مع بنود مفتوحة", "FAIL": "فاشل"},
        "category": {"matched_within_checked_scope": "مطابق ضمن نطاق الفحص", "potential_mismatch": "عدم تطابق محتمل، يلزم مراجعة بشرية",
                     "insufficient_data": "بيانات غير كافية", "not_comparable": "غير قابل للمقارنة"},
        "line": "{{rule}} {{item}} ({{check}}): A {{a}} | B {{b}}",
        "none": "(لا يوجد)", "withheld": "[نص محجوب]",
    },
}


LEADS_WITH_NUMBER = re.compile(r"^[+-]?\d")


def _shown_value(raw, labels, opaque, limit=24):
    """One compared value for the detailed lines. An empty side says so (it is information, not a blank); with opaque references a text value (a party name, an address)
    is withheld and only numbers, dates and quantities are shown."""
    text = single_line(raw, limit)
    if not text:
        return labels["none"]
    if opaque and not LEADS_WITH_NUMBER.match(text):
        return labels["withheld"]
    return text


def _distinct(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def pdf_layout(report, verification, options):
    """-> (Layout, facts, refs): every statement of the report as an identified segment. `format_pdf_whatsapp` renders it in the canonical order."""
    L = LABELS[options.language]
    det, run = report["deterministic"], report["run"]
    comp = det.get("comparison") if _compared(report) else None
    frame = [L["title"], L["disclaimer"], L["data_synthetic"] if options.data_class == "synthetic" else L["data_authorized"], ""]
    facts = {"digest": report["content_digest"], "compared": bool(comp)}
    refs = OpaqueRefs() if options.opaque_refs else None
    segs, pool, hidden_base = [], [], 0
    if not comp:
        facts["refusal_codes"] = _refusal_codes(report)
        segs.append(Segment("not_compared", (fill(L["not_compared"], codes=", ".join(facts["refusal_codes"])),)))
    else:
        oa, pair = comp["overall_assessment"], comp["pair"]
        counts = oa["outcome_counts"]
        review = counts["REQUIRES_REVIEW"] + counts["AMBIGUOUS"] + counts["NOT_COMPARABLE"] + counts["MISSING_VALUE"]
        cat = oa.get("result_category")
        segs.append(Segment("pair", (fill(L["pair"], pair=pair.get("label") or pair.get("pair_id")),)))
        segs.append(Segment("result", (fill(L["result"], category=L["category"].get(cat, str(cat).replace("_", " "))),)))
        segs.append(Segment("checks", (fill(L["checks"], total=sum(counts.values()), match=counts["MATCH"], mismatch=counts["MISMATCH"], review=review),)))
        reasons = _distinct(code for f in comp["findings"] if f["outcome"] != "MATCH" for code in f.get("reason_codes") or [])
        if reasons:
            segs.append(Segment("reasons", (fill(L["reasons"], reasons=", ".join(reasons[:6])),)))
        segs.append(Segment("human_review", (fill(L["review"], yn=L["yes"] if oa.get("human_review_needed") else L["no"]),)))
        facts.update({"counts": counts, "category": cat, "reasons": reasons, "human_review": bool(oa.get("human_review_needed"))})
        if options.detail_level == "detailed":
            rows = [f for f in comp["findings"] if f["outcome"] != "MATCH"]
            for f in rows[: options.max_findings]:
                item = f.get("item_key")
                item = (refs.ref("item", item) if refs is not None else single_line(item, 24)) if item else "-"
                pool.append(FindingLine(f["finding_id"], fill(L["line"], rule=f["rule_id"], item=item, check=single_line(f.get("check"), 60),
                                                              a=_shown_value(f["sides"]["A"].get("raw_value"), L, refs is not None),
                                                              b=_shown_value(f["sides"]["B"].get("raw_value"), L, refs is not None))))
            hidden_base = max(0, len(rows) - len(pool))
    codes = _distinct(u["code"] for u in verification.unresolved)
    if comp:                                      # without a comparison the line above already states why; repeating it as an "open item" would only add noise
        segs.append(Segment("open_items", (fill(L["open"], n=len(verification.unresolved), codes=", ".join(codes[:4])) if verification.unresolved else L["none_open"],)))
    tail = [fill(L["verify"], status=L["status"][verification.status], ok=verification.passed_count, total=len(verification.checks)), fill(L["ref"], ref=report["content_digest"][:12])]
    return Layout(frame, segs, pool, hidden_base, tail, lambda n: fill(L["more"], n=n), options.max_chars), facts, refs


def format_pdf_whatsapp(report, verification, options):
    layout, facts, refs = pdf_layout(report, verification, options)
    text, _hidden = layout.compose()
    assert_no_placeholders(text)
    return text, facts, refs


def pdf_report(report, options=None):
    options = options or ReportOptions()
    verification = verify_pdf_report(report)
    if verification.status != STATUS_FAIL:                   # the label on the message must not contradict what the agent recorded about the documents
        labelled_synthetic = options.data_class == "synthetic"
        verification.add("DATA_CLASS_MATCHES_ATTESTATION", not labelled_synthetic or synthetic_attested(report),
                         "the message is labelled synthetic only when the agent recorded a synthetic attestation" if labelled_synthetic else "labelled as authorized by the operator")
    if verification.status == STATUS_FAIL:
        raise ReportRefused(verification)
    try:
        layout, facts, refs = pdf_layout(report, verification, options)
        text, _hidden = layout.compose()
        assert_no_placeholders(text)
    except MALFORMED as exc:                    # verified, yet a field the formatter needs is unreadable: refuse rather than send a partial report
        verification.add("REPORT_BUILDABLE", False, "the report could not be built from this result (%s)" % type(exc).__name__)
        raise ReportRefused(verification)
    return ReportBundle("pdf_comparison", verification, text, facts, options, local_refs=refs, layout=layout)
