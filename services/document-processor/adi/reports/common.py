"""Shared report types, exact-decimal formatting and the fit-to-budget step. No LLM, no network, no clock: a report is a pure function of a verified structured result."""
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ..privacy import PLACEHOLDER_RE, assemble

LANGUAGES = ("en", "ar")
DETAIL_LEVELS = ("summary", "detailed")
STATUS_PASS, STATUS_OPEN, STATUS_FAIL = "PASS", "PASS_WITH_OPEN_ITEMS", "FAIL"

# ISO 4217 minor units for the currencies this team is likely to meet; any other code uses 2. Values are padded to this precision, never rounded.
MINOR_UNITS = {"KWD": 3, "BHD": 3, "OMR": 3, "JOD": 3, "TND": 3, "LYD": 3, "IQD": 3, "JPY": 0, "KRW": 0, "CLP": 0, "VND": 0}


# What a structurally wrong input can raise while it is read. Verification turns these into a failed check, never into a traceback.
MALFORMED = (KeyError, IndexError, TypeError, AttributeError, ValueError, ArithmeticError)


class ReportError(Exception):
    pass


class ReportRefused(ReportError):
    """Deterministic verification failed: no deliverable report exists."""

    def __init__(self, verification):
        self.verification = verification
        super().__init__("verification failed: %s" % ", ".join(c.id for c in verification.checks if not c.ok))


@dataclass(frozen=True)
class Check:
    id: str
    ok: bool
    detail: str = ""


@dataclass
class Verification:
    checks: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)       # [{"code", "finding_id", "rule_id"}] cases awaiting review; they do not fail verification, they are reported
    notes: list = field(default_factory=list)            # scope notes (for example a field that was not compared); stated in the report, not counted as open

    def add(self, check_id, ok, detail=""):
        self.checks.append(Check(check_id, bool(ok), detail))

    @property
    def status(self):
        if any(not c.ok for c in self.checks):
            return STATUS_FAIL
        return STATUS_OPEN if self.unresolved else STATUS_PASS

    @property
    def passed_count(self):
        return sum(1 for c in self.checks if c.ok)


@dataclass
class ReportOptions:
    language: str = "en"
    detail_level: str = "summary"
    max_chars: int = 1000
    max_findings: int = 5
    data_class: str = "synthetic"
    opaque_refs: bool = False

    def __post_init__(self):
        if self.language not in LANGUAGES:
            raise ReportError("language must be one of %s" % (LANGUAGES,))
        if self.detail_level not in DETAIL_LEVELS:
            raise ReportError("detail level must be one of %s" % (DETAIL_LEVELS,))
        if not 200 <= self.max_chars <= 1600:
            raise ReportError("max_chars must be between 200 and 1600")
        if not isinstance(self.max_findings, int) or isinstance(self.max_findings, bool) or not 0 <= self.max_findings <= 50:
            raise ReportError("max_findings must be a whole number between 0 and 50")


@dataclass
class ReportBundle:
    kind: str
    verification: Verification
    text: str
    facts: dict
    options: ReportOptions
    local_refs: object = None            # OpaqueRefs when opaque references were used; stays on this machine
    layout: object = None                # the report as identified segments (see Layout); lets a later step recompose the same statements
    @property
    def content_sha256(self):
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def dec(value):
    """Exact Decimal of a stored value, or None. NaN and Infinity are not numbers a report may state, so they read as 'not a number' too."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def fmt_amount(value, currency=None, signed=False):
    """Exact decimal text. Pads to the currency's minor units (KWD 3, USD 2) and keeps any extra digits; never rounds."""
    d = value if isinstance(value, Decimal) else dec(value)
    if d is None:
        return str(value)
    places = MINOR_UNITS.get((currency or "").upper(), 2)
    text = format(d, "f")
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0")
    frac = frac.ljust(places, "0")
    out = whole + ("." + frac if frac else "")
    if signed and d > 0:
        out = "+" + out
    return out


def fmt_quantity(value, signed=False):
    d = value if isinstance(value, Decimal) else dec(value)
    if d is None:
        return str(value)
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if signed and d > 0:
        text = "+" + text
    return text or "0"


def build_text(head, optional, tail, max_chars, more=None, hidden_base=0):
    """head + optional + tail, one line each. When too long, optional lines are dropped from their end, one at a time (a line is never cut in half) and
    `more(hidden_count)` states how many are not shown. Raises ReportError when head + tail alone do not fit. Returns (text, hidden_count)."""
    kept = list(optional)

    def render():
        hidden = hidden_base + len(optional) - len(kept)
        return "\n".join(head + kept + ([more(hidden)] if hidden and more else []) + tail), hidden
    text, hidden = render()
    while len(text) > max_chars and kept:
        kept.pop()
        text, hidden = render()
    if len(text) > max_chars:
        raise ReportError("the mandatory part of the report exceeds %d characters" % max_chars)
    return text, hidden


@dataclass(frozen=True)
class Segment:
    """One statement block of a report (a count line, the amounts block, the open-items line ...). `id` names it without revealing its content."""
    id: str
    lines: tuple


@dataclass(frozen=True)
class FindingLine:
    source_id: str          # the agent's own finding id; it never reaches a model (a model sees an opaque reference)
    line: str


@dataclass
class Layout:
    """A report as data: a fixed frame, ordered statement segments, an optional pool of per-finding lines and a fixed tail. `compose` renders the SAME text the formatters always
    produced when given the canonical order; the reflection workflow composes it from a validated draft's order instead."""
    frame: list
    segments: list
    findings: list = field(default_factory=list)
    findings_hidden_base: int = 0
    tail: list = field(default_factory=list)
    more: object = None
    max_chars: int = 1000

    def compose(self, segment_ids=None, finding_ids=None, extra_tail=(), note_lines=()):
        by_id = {s.id: s for s in self.segments}
        order = list(by_id) if segment_ids is None else list(segment_ids)
        head = list(self.frame) + [line for sid in order for line in by_id[sid].lines] + list(note_lines)
        pool = {f.source_id: f for f in self.findings}
        chosen = [pool[i] for i in (pool if finding_ids is None else finding_ids)]
        optional = [""] + [f.line for f in chosen] if chosen else []
        hidden_base = self.findings_hidden_base + (len(pool) - len(chosen))
        return build_text(head, optional, list(extra_tail) + list(self.tail), self.max_chars, more=self.more, hidden_base=hidden_base)


def fill(template, **values):
    return assemble(template, values)


def assert_no_placeholders(text):
    if PLACEHOLDER_RE.search(text):
        raise ReportError("report text still contains an unresolved placeholder")
