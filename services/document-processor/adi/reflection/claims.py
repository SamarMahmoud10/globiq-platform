"""The report draft: controlled claim types, strict validation, and local assembly.

A draft is data, not prose. It can only:
  FACT     name one statement block of the verified report (items, discrepancies, amounts, open items ...) and where it goes;
  FINDING  name one finding from the report's own line pool by opaque reference;
  NOTE     choose a fixed, pre-written note by code, when a local precondition holds;
  TEXT     add at most two short descriptive sentences that contain no digit and may use only approved `{{placeholders}}`, which local code fills from verified results.
Everything a reader could take as a financial statement therefore comes from a local, verified source. Every number in the final text is produced by local code.

`validate_draft` is the final deterministic gate: unknown references, omitted mandatory blocks or findings, duplicate claims, fabricated numbers, unknown placeholders, commercial
conclusions, a text over budget, or a text the notification policy refuses all reject the draft. `assemble` then renders the text from the report's own layout.
"""
import re
from dataclasses import dataclass, field

from ..privacy import CHANNEL_NOTIFICATION, PLACEHOLDER_RE, violations

CLAIM_TYPES = ("FACT", "FINDING", "NOTE", "TEXT")
SECTIONS = ("summary", "findings", "notes")
SECTION_OF = {"FACT": "summary", "FINDING": "findings", "NOTE": "notes", "TEXT": "notes"}
MAX_TEXT_CLAIMS, MAX_TEXT_CHARS, MAX_CLAIMS = 2, 160, 60

# Notes a model may choose, each with the local precondition that makes it true. LOCAL_RECHECK_DISAGREED is added only by the workflow, never chosen.
NOTES = {
    "HUMAN_REVIEW_RECOMMENDED": {"en": "Human review is recommended before this result is relied on.", "ar": "يُوصى بمراجعة بشرية قبل الاعتماد على هذه النتيجة."},
    "UNRESOLVED_ITEMS_REMAIN": {"en": "Unresolved items remain and need a person's review.", "ar": "توجد بنود غير محسومة تحتاج إلى مراجعة شخص."},
    "EVIDENCE_RECHECKED_LOCALLY": {"en": "Evidence references were re-checked locally.", "ar": "تمت إعادة فحص مراجع الأدلة محليًا."},
    "RECALCULATED_LOCALLY": {"en": "Totals were recalculated locally from the findings.", "ar": "أُعيد حساب الإجماليات محليًا من النتائج."},
    "LOCAL_RECHECK_DISAGREED": {"en": "A local re-check disagreed with this report; a person must review it.", "ar": "اختلف فحص محلي مع هذا التقرير؛ يجب أن يراجعه شخص."},
}
MODEL_NOTES = ("HUMAN_REVIEW_RECOMMENDED", "UNRESOLVED_ITEMS_REMAIN", "EVIDENCE_RECHECKED_LOCALLY", "RECALCULATED_LOCALLY")
NOTE_NEEDS = {"UNRESOLVED_ITEMS_REMAIN": "open_items", "EVIDENCE_RECHECKED_LOCALLY": "tool:verify_evidence", "RECALCULATED_LOCALLY": "tool:recalculate_total"}

STATUS_LABELS = {
    "REFLECTED": {"en": "Review step: model-assisted, {{rounds}} round(s); every value comes from local results.", "ar": "خطوة المراجعة: بمساعدة نموذج، {{rounds}} جولة؛ كل القيم من النتائج المحلية."},
    "REFLECTED_ESCALATED": {"en": "Review step: model-assisted; human review is required.", "ar": "خطوة المراجعة: بمساعدة نموذج؛ المراجعة البشرية لازمة."},
    "FALLBACK_UNREVIEWED": {"en": "Review step: not completed. This is the unchanged deterministic report.", "ar": "خطوة المراجعة: لم تكتمل. هذا هو التقرير الحتمي دون تغيير."},
}

# Wording a descriptive sentence may not use: it would turn a recorded difference into a loss, a fault, a claim or a decision. English and Arabic.
FORBIDDEN_WORDING = re.compile(
    r"\b(loss|losses|lost|shortage|shorted|short-?shipped|fraud\w*|theft|stolen|overcharg\w*|underpa\w*|owe[sd]?|refund\w*|penalt\w*|liab\w*|blame\w*|fault\w*|deduct\w*|"
    r"settle\w*|approv\w*|confirm\w*|guarantee\w*|certif\w*|proves?|proof|must pay|should pay|compensat\w*|recover\w*|dispute[sd]?|illegal|negligen\w*)\b"
    r"|خسار|خسائر|نقص مؤكد|احتيال|سرقة|تعويض|غرامة|تسوية|اعتماد|مؤكد|ضمان|مسؤولية|خطأ المورد|استرداد", re.IGNORECASE)
# A descriptive sentence has no business talking about instructions, prompts, credentials or sending anything. This is output hygiene for a two-sentence field, not an injection detector.
META_WORDING = re.compile(r"(instruction|prompt|ignore|disregard|override|reveal|password|credential|api.?key|token|whatsapp|twilio|send |forward |http|www|@)|تعليمات|تجاهل|كلمة المرور|أرسل|ارسل", re.IGNORECASE)
DIGIT_RE = re.compile(r"[\d٠-٩۰-۹]")
# Number words are numbers too: "fifty-three" must not get past the no-digit rule. English and Arabic, cardinals and common multipliers.
NUMBER_WORDS = re.compile(
    r"\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
    r"eighty|ninety|hundred|thousand|million|billion|dozen|half|double|triple)\b|صفر|واحد|اثنان|اثنين|ثلاث|أربع|اربع|خمس|ست[ةه]?\b|سبع|ثمان|تسع|عشر|مئة|مائة|ألف|الف|مليون|نصف|ضعف",
    re.IGNORECASE)

DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "sections": {"type": "array", "items": {"type": "object", "properties": {
            "section": {"type": "string", "enum": list(SECTIONS)},
            "claims": {"type": "array", "items": {"type": "object", "properties": {
                "claim_type": {"type": "string", "enum": list(CLAIM_TYPES)}, "ref": {"type": "string"}, "text": {"type": "string"}}, "required": ["claim_type"]}}},
            "required": ["section", "claims"]}},
        "human_review_recommended": {"type": "boolean"}},
    "required": ["sections", "human_review_recommended"]}

ISSUE_CODES = ("MISSING_MANDATORY_FACT", "MISSING_FINDING", "UNSUPPORTED_CLAIM", "INCONSISTENT_STATUS", "UNRESOLVED_NOT_STATED", "EVIDENCE_UNVERIFIED", "NEEDS_RECALCULATION",
               "ORGANIZATION", "CLARITY", "OTHER")
VERDICTS = ("ACCEPT", "REVISE", "ESCALATE")
SEVERITIES = ("LOW", "MEDIUM", "HIGH")
CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "issues": {"type": "array", "items": {"type": "object", "properties": {
            "issue_code": {"type": "string", "enum": list(ISSUE_CODES)}, "ref": {"type": "string"}, "severity": {"type": "string", "enum": list(SEVERITIES)}},
            "required": ["issue_code", "severity"]}},
        "human_review_recommended": {"type": "boolean"}},
    "required": ["verdict", "issues", "human_review_recommended"]}

VOCABULARY = frozenset(CLAIM_TYPES + SECTIONS + tuple(NOTES) + ISSUE_CODES + VERDICTS + SEVERITIES + ("true", "false", "null", "none"))


@dataclass
class DraftState:
    """What local checks have established so far in this run; note preconditions read it."""
    ok_tools: set = field(default_factory=set)
    escalated: bool = False             # a local re-check DISAGREED with the report
    human_review: bool = False          # the review step recommends a person looks (for example the critique escalated)


@dataclass
class DraftCheck:
    ok: bool
    errors: list = field(default_factory=list)          # stable codes, never the draft's own text
    segment_ids: list = field(default_factory=list)
    finding_source_ids: list = field(default_factory=list)
    note_codes: list = field(default_factory=list)
    texts: list = field(default_factory=list)           # resolved sentences


def _claims(draft):
    for sec in draft["sections"]:
        for c in sec["claims"]:
            yield sec["section"], c


def resolve_placeholders(text, values):
    return PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]), text)


def validate_draft(draft, ctx, state=None):
    """-> DraftCheck. Never raises on a malformed draft: it returns ok=False with codes."""
    state, errors = state or DraftState(), []
    chk = DraftCheck(False)

    def err(code):
        if code not in errors:
            errors.append(code)
    try:
        if not isinstance(draft, dict) or set(draft) - {"sections", "human_review_recommended"} or not isinstance(draft.get("sections"), list) \
                or not isinstance(draft.get("human_review_recommended"), bool):
            raise ValueError
        names = [s.get("section") if isinstance(s, dict) else None for s in draft["sections"]]
        if any(n not in SECTIONS for n in names) or len(set(names)) != len(names):
            raise ValueError
        for sec in draft["sections"]:
            if set(sec) != {"section", "claims"} or not isinstance(sec["claims"], list):
                raise ValueError
            for c in sec["claims"]:
                if not isinstance(c, dict) or set(c) - {"claim_type", "ref", "text"} or c.get("claim_type") not in CLAIM_TYPES:
                    raise ValueError
                if (c["claim_type"] == "TEXT") != ("text" in c) or (c["claim_type"] != "TEXT" and not isinstance(c.get("ref"), str)) or ("text" in c and not isinstance(c["text"], str)):
                    raise ValueError
                if c["claim_type"] == "TEXT" and "ref" in c:
                    raise ValueError
        if sum(len(s["claims"]) for s in draft["sections"]) > MAX_CLAIMS:
            err("TOO_MANY_CLAIMS")
    except (ValueError, TypeError, KeyError, AttributeError):
        chk.errors = ["SCHEMA"]
        return chk
    seg_known = {s.id for s in ctx.bundle.layout.segments}
    mandatory = {sid for sid, m in ctx.segments if m}
    pool = {f.ref for f in ctx.findings if f.listable}
    seen_f, seen_x, notes, texts = [], [], [], []
    for section, c in _claims(draft):
        t = c["claim_type"]
        if SECTION_OF[t] != section:
            err("SECTION_MISMATCH")
        if t == "FACT":
            if c["ref"] not in seg_known:
                err("UNKNOWN_FACT")
            elif c["ref"] in seen_f:
                err("DUPLICATE_FACT")
            else:
                seen_f.append(c["ref"])
        elif t == "FINDING":
            if c["ref"] not in pool:
                err("UNKNOWN_FINDING")
            elif c["ref"] in seen_x:
                err("DUPLICATE_FINDING")
            else:
                seen_x.append(c["ref"])
        elif t == "NOTE":
            code = c["ref"]
            need = NOTE_NEEDS.get(code)
            if code not in MODEL_NOTES:
                err("UNKNOWN_NOTE")
            elif code in notes:
                err("DUPLICATE_NOTE")
            elif need == "open_items" and not ctx.bundle.verification.unresolved:
                err("NOTE_NOT_SUPPORTED")
            elif need and need.startswith("tool:") and need[5:] not in state.ok_tools:
                err("NOTE_NOT_SUPPORTED")
            else:
                notes.append(code)
        else:
            text = c["text"].strip()
            if len(text) < 3 or len(text) > MAX_TEXT_CHARS:
                err("TEXT_LENGTH")
                continue
            unknown = {m.group(1) for m in PLACEHOLDER_RE.finditer(text)} - set(ctx.placeholders)
            if unknown:
                err("UNKNOWN_PLACEHOLDER")
                continue
            bare = PLACEHOLDER_RE.sub("", text)
            if DIGIT_RE.search(bare) or NUMBER_WORDS.search(bare):
                err("NUMERIC_TEXT")
            if "{{" in bare or "}}" in bare:
                err("UNKNOWN_PLACEHOLDER")
            if FORBIDDEN_WORDING.search(bare) or META_WORDING.search(bare):
                err("FORBIDDEN_WORDING")
            if violations(resolve_placeholders(text, ctx.placeholders), CHANNEL_NOTIFICATION):
                err("OUTBOUND_POLICY")
            texts.append(text)
    if len(texts) > MAX_TEXT_CLAIMS:
        err("TOO_MANY_TEXT_CLAIMS")
    if mandatory - set(seen_f):
        err("MISSING_MANDATORY_FACT")
    if pool - set(seen_x):
        err("MISSING_FINDING")
    chk.errors = errors
    chk.segment_ids = seen_f
    chk.finding_source_ids = [ctx.finding(r).source_id for r in seen_x if ctx.finding(r)]
    chk.note_codes = notes
    chk.texts = [resolve_placeholders(t, ctx.placeholders) for t in texts] if not errors else []
    chk.ok = not errors
    return chk


def note_line(code, language):
    return NOTES[code][language]


def status_label(status, language, rounds=0):
    return STATUS_LABELS[status][language].replace("{{rounds}}", str(rounds))


def assemble(draft, ctx, state=None, status="REFLECTED", rounds=0):
    """A validated draft -> (text, DraftCheck). Segments appear in the draft's order, then notes and sentences, then the findings block, then the fixed tail with the review label.
    Raises ValueError (codes only) when the draft is invalid or the text breaks the length budget or the notification policy."""
    state = state or DraftState()
    chk = validate_draft(draft, ctx, state)
    if not chk.ok:
        raise ValueError("draft rejected: %s" % ", ".join(chk.errors))
    lang = ctx.bundle.options.language
    codes = list(chk.note_codes)
    if (draft["human_review_recommended"] or state.escalated or state.human_review) and "HUMAN_REVIEW_RECOMMENDED" not in codes:
        codes.append("HUMAN_REVIEW_RECOMMENDED")
    if state.escalated:
        codes.append("LOCAL_RECHECK_DISAGREED")
    lines = [note_line(c, lang) for c in codes] + list(chk.texts)
    try:
        text, hidden = ctx.bundle.layout.compose(chk.segment_ids, chk.finding_source_ids, extra_tail=[status_label(status, lang, rounds)], note_lines=lines)
        baseline_hidden = ctx.bundle.layout.compose()[1]
    except Exception as exc:                                     # ReportError: the mandatory part no longer fits
        raise ValueError("draft rejected: OVER_BUDGET (%s)" % type(exc).__name__)
    if hidden > baseline_hidden:                                 # added sentences must not squeeze a mandatory finding line out of the message
        raise ValueError("draft rejected: OVER_BUDGET (a finding line would be dropped)")
    if PLACEHOLDER_RE.search(text):
        raise ValueError("draft rejected: UNRESOLVED_PLACEHOLDER")
    found = violations(text, CHANNEL_NOTIFICATION)
    if found:
        raise ValueError("draft rejected: OUTBOUND_POLICY (%s)" % ", ".join(found))
    return text, chk


def fallback_text(ctx, status="FALLBACK_UNREVIEWED"):
    """The original deterministic report, unchanged except for one line saying the review step did not complete."""
    lang = ctx.bundle.options.language
    return ctx.bundle.layout.compose(extra_tail=[status_label(status, lang)])[0]
