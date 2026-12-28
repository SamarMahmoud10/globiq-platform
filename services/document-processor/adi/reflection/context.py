"""The privacy-approved context: the only description of a report a model ever receives, and the local mapping that gives its references meaning.

Outbound (`payload`): a generic workflow type, the verification status, the statement blocks by NAME (never their text), findings by opaque reference with category, status, rule
code, measure kind and evidence status, counts of findings per category and status, the names of the approved placeholders, and the notes a model may choose. No value, amount,
item, party, document name, row, cell or file ever appears: there is no payload key that could carry one.

Local-only: the result itself, the finding map (FND-001 -> the agent's finding id), the placeholder values, the evidence references and the vault built from the whole result.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from ..reports import excel as X
from ..reports import pdf as D
from ..reports.common import dec, fmt_amount, fmt_quantity
from . import claims as K
from .vault import ConfidentialVault

MAX_FINDINGS_IN_CONTEXT = 20
FIELD_SHORT = {"XR-AMT-PO": "po", "XR-AMT-RECEIVED": "received", "XR-AMT-OUTSTANDING": "outstanding"}
WORKFLOW = {"excel_reconciliation": "excel_reconciliation", "pdf_comparison": "pdf_document_comparison"}


@dataclass(frozen=True)
class FindingInfo:
    ref: str                  # FND-001: what a model may name
    source_id: str            # the agent's own finding id: local only
    category: str
    status: str
    rule_id: str
    measure: str
    evidence: str             # VERIFIED | MISSING | NOT_REQUIRED
    evidence_ref: str         # EVD-001 or ""
    listable: bool            # present in the report's line pool: a draft may place it


@dataclass
class ReflectionContext:
    kind: str
    bundle: object
    source: object                                  # the verified agent result, local only
    blobs: object = None
    findings: list = field(default_factory=list)
    segments: list = field(default_factory=list)    # [(segment id, mandatory)]
    placeholders: dict = field(default_factory=dict)
    manual: object = None

    def finding(self, ref):
        return next((f for f in self.findings if f.ref == ref), None)

    def finding_by_source(self, source_id):
        return next((f for f in self.findings if f.source_id == source_id), None)

    @property
    def workflow(self):
        return WORKFLOW[self.kind]

    def vault_source(self):
        """Everything confidential this run holds: the whole result, every rendered placeholder value and the finding map."""
        return {"result": self.source, "placeholders": dict(self.placeholders), "findings": [f.source_id for f in self.findings]}

    def vault(self, public_text=""):
        return ConfidentialVault(self.vault_source(), exempt=sorted(self.public_vocabulary()) + [public_text])

    def public_vocabulary(self):
        vocab = set(K.VOCABULARY) | {s for s, _ in self.segments} | set(self.placeholders) | {self.workflow, self.bundle.verification.status, self.bundle.options.language}
        for f in self.findings:
            vocab |= {f.category, f.status, f.rule_id, f.measure, f.evidence, f.ref, f.evidence_ref}
        return {v for v in vocab if v}

    def baseline_draft(self):
        """The canonical draft: every block in the report's own order and every pooled finding. Composing it reproduces the deterministic report."""
        return {"sections": [{"section": "summary", "claims": [{"claim_type": "FACT", "ref": s} for s, _ in self.segments]},
                             {"section": "findings", "claims": [{"claim_type": "FINDING", "ref": f.ref} for f in self.findings if f.listable]},
                             {"section": "notes", "claims": []}],
                "human_review_recommended": False}

    def payload(self):
        """The privacy-approved description of this report for a model."""
        counts = {}
        for f in self.findings:
            counts[(f.category, f.status)] = counts.get((f.category, f.status), 0) + 1
        shown = self.findings[:MAX_FINDINGS_IN_CONTEXT]
        return {"workflow": self.workflow, "language": self.bundle.options.language, "verification": self.bundle.verification.status,
                "facts": [{"fact_ref": s, "kind": "segment", "mandatory": m} for s, m in self.segments],
                "findings": [{"finding_ref": f.ref, "category": f.category, "status": f.status, "rule_id": f.rule_id, "measure": f.measure, "evidence": f.evidence,
                              "evidence_ref": f.evidence_ref, "listable": f.listable} for f in shown],
                "omitted": max(0, len(self.findings) - len(shown)),
                "counts": [{"category": c, "status": s, "n": n} for (c, s), n in sorted(counts.items())],
                "placeholders": sorted(self.placeholders),
                "allowed_notes": list(K.MODEL_NOTES),
                "limits": {"max_text_claims": K.MAX_TEXT_CLAIMS, "max_text_chars": K.MAX_TEXT_CHARS}}


def _evidence_excel(f, global_ok):
    primary = bool((f.get("evidence") or {}).get("primary"))
    if f["status"] == "MISMATCH":
        return "VERIFIED" if primary and global_ok else "MISSING"
    return "VERIFIED" if primary and global_ok else "NOT_REQUIRED"


def _evidence_pdf(f):
    sides = [f["sides"][k] for k in ("A", "B")]
    present = [s for s in sides if s.get("present")]
    if not present:
        return "NOT_REQUIRED"
    return "VERIFIED" if all(s.get("evidence_id") and s.get("evidence_status") in D.GOOD_EVIDENCE for s in present) else "MISSING"


def _infos(rows, pool_ids):
    """rows: [(source_id, category, status, rule_id, measure, evidence)] in the report's own order. `pool_ids` is the layout's pool in its order: pooled findings come first, in that order."""
    rank = {sid: i for i, sid in enumerate(pool_ids)}
    ordered = sorted(rows, key=lambda r: (rank.get(r[0], len(rank)),))      # stable: the rest keep the report's own order
    out, ev = [], 0
    for n, (sid, cat, status, rule, measure, evidence) in enumerate(ordered, 1):
        ref = ""
        if evidence != "NOT_REQUIRED":
            ev += 1
            ref = "EVD-%03d" % ev
        out.append(FindingInfo("FND-%03d" % n, sid, cat, status, rule, measure, evidence, ref, sid in pool_ids))
    return out


def excel_placeholders(bundle):
    f, h = bundle.facts, bundle.facts["headline"]
    ph = {"matched": str(f["matched"]), "only_a": str(f["only_a"]), "only_b": str(f["only_b"]), "total_discrepancies": str(h["total_discrepancies"]),
          "quantity": str(h["quantity_discrepancies"]), "monetary": str(h["monetary_discrepancies"]), "missing": str(h["missing_or_duplicate_items"]),
          "returns": str(h["returns_or_exceptions"]), "open_count": str(f["open_count"])}
    if f["currency"]:
        ph["currency"] = f["currency"]
        for x in f["fields"]:
            if x["compared"]:
                k = "amount_" + FIELD_SHORT[x["rule_id"]]
                ph.update({k + "_positive": fmt_amount(x["positive"], f["currency"], True), k + "_negative": fmt_amount(x["negative"], f["currency"]),
                           k + "_gross": fmt_amount(x["gross"], f["currency"]), k + "_positive_count": str(x["positive_n"]), k + "_negative_count": str(x["negative_n"])})
    return ph


def build_excel_context(result, bundle, blobs=None, manual=None):
    """`bundle` is the deterministic report already built (and verified) from `result`."""
    ev = result["evidence_self_check"]
    global_ok = bool(ev.get("checked")) and ev.get("verified") == ev.get("checked") and not ev.get("failed")
    rows = [(f["finding_id"], f["category"], f["status"], f["rule_id"], (f.get("measure") or {}).get("kind") or "NONE", _evidence_excel(f, global_ok)) for f in result["findings"]]
    pool = [fl.source_id for fl in bundle.layout.findings]
    seg_ids = [s.id for s in bundle.layout.segments]
    return ReflectionContext("excel_reconciliation", bundle, result, blobs, _infos(rows, pool), [(s, True) for s in seg_ids], excel_placeholders(bundle), manual)


def pdf_placeholders(bundle, report):
    comp = (report.get("deterministic") or {}).get("comparison") if bundle.facts.get("compared") else None
    ph = {"open_count": str(len(bundle.verification.unresolved))}
    if comp:
        c = bundle.facts["counts"]
        ph.update({"total_checks": str(sum(c.values())), "matches": str(c["MATCH"]), "mismatches": str(c["MISMATCH"]),
                   "review_count": str(c["REQUIRES_REVIEW"] + c["AMBIGUOUS"] + c["NOT_COMPARABLE"] + c["MISSING_VALUE"])})
    return ph


def build_pdf_context(report, bundle):
    comp = (report.get("deterministic") or {}).get("comparison") if bundle.facts.get("compared") else None
    rows = []
    if comp:
        rows = [(f["finding_id"], f.get("result_category") or "unknown", f["outcome"], f["rule_id"], "NONE", _evidence_pdf(f)) for f in comp["findings"] if f["outcome"] != "MATCH"]
    pool = [fl.source_id for fl in bundle.layout.findings]
    return ReflectionContext("pdf_comparison", bundle, report, None, _infos(rows, pool), [(s.id, True) for s in bundle.layout.segments], pdf_placeholders(bundle, report))


def build_context(kind, source, bundle, blobs=None, manual=None):
    if kind == "excel":
        return build_excel_context(source, bundle, blobs, manual)
    if kind == "pdf":
        return build_pdf_context(source, bundle)
    raise ValueError("kind must be excel or pdf")
