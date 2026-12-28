"""The confidential-value vault: every string and every amount the local result contains, kept on this machine, so that nothing outbound can carry one of them.

The allowlisted context builder is the first defence (it never puts a value in a payload). The vault is the second and independent one: it is built from the WHOLE result, not from
what the builder chose to copy, and it refuses any outbound text that contains one of its literals. A bug in the builder, a new field, or a tool that echoes a value is caught here.

What counts as a literal:
  * every string in the result, normalised (case, whitespace), of at least 4 characters, unless it is a public word (a closed-vocabulary term the builder itself emits or a word of
    a registered prompt);
  * every number in the result that has a decimal part or at least 4 digits, compared as a number (30.25 and 30.250 are the same literal; 1,234.50 too).
Whole numbers below 1000 are structurally excluded from payloads (counts of findings are the only integers sent) and cannot be told apart from those counts, so they are not literals.
"""
import re
from decimal import Decimal, InvalidOperation

from ..privacy import OutboundViolation, canonical_json

NUMBER_RE = re.compile(r"(?<![\w.])-?\d(?:[\d,]*\d)?(?:\.\d+)?")
WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
MIN_LITERAL = 4
MODEL_TEXT_RE = re.compile(r'"text":"(?:[^"\\]|\\.)*"')


def _norm(s):
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def _number(text):
    try:
        d = Decimal(str(text).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return d.normalize() if d.is_finite() else None


def _material(d, raw):
    return "." in str(raw) or len(str(abs(d.to_integral_value()))) >= 4


class ConfidentialVault:
    def __init__(self, source, exempt=()):
        self.exempt_words = {_norm(w) for w in exempt} | {w for e in exempt for w in map(_norm, WORD_RE.findall(str(e)))}
        self.exempt_numbers = {n for n in (_number(m) for e in exempt for m in NUMBER_RE.findall(str(e))) if n is not None}
        self._strings, self._numbers = set(), set()
        self._walk(source)

    def _walk(self, node):
        if isinstance(node, dict):
            for v in node.values():                       # keys are schema words; values are data
                self._walk(v)
        elif isinstance(node, (list, tuple)):
            for v in node:
                self._walk(v)
        elif isinstance(node, bool) or node is None:
            return
        elif isinstance(node, (int, float, Decimal)):
            self._add_number(node, node)
        elif isinstance(node, str):
            n = _number(node)
            if n is not None:
                self._add_number(n, node)
            s = _norm(node)
            if len(s) >= MIN_LITERAL and s not in self.exempt_words:
                self._strings.add(s)

    def _add_number(self, value, raw):
        d = _number(value)
        if d is not None and d != 0 and _material(d, raw) and d not in self.exempt_numbers:
            self._numbers.add(d)

    def __len__(self):
        return len(self._strings) + len(self._numbers)

    def find(self, text):
        """-> the number of distinct confidential literals found in `text` (0 = clean). The literals themselves are never returned or logged."""
        low, hits = _norm(text), 0
        for lit in self._strings:
            i = low.find(lit)
            while i >= 0:
                before = low[i - 1] if i else " "
                after = low[i + len(lit)] if i + len(lit) < len(low) else " "
                if not before.isalnum() and not after.isalnum():
                    hits += 1
                    break
                i = low.find(lit, i + 1)
        for m in NUMBER_RE.findall(str(text)):
            if "." not in m and len(re.sub(r"\D", "", m)) < 4:           # a small whole number is a count, not an amount (see the module note)
                continue
            d = _number(m)
            if d is not None and d in self._numbers:
                hits += 1
        return hits

    def check(self, text):
        """The outbound guard: raises OutboundViolation (CONFIDENTIAL_VALUE) when the text carries a literal of this vault."""
        if self.find(text):
            raise OutboundViolation(["CONFIDENTIAL_VALUE"])

    def check_outbound(self, text):
        """The guard for every model request. Sentences the MODEL wrote (a draft's `text` members, echoed back to it) are not scanned: they cannot contain local data, and a common
        word of a generic role (supplier, buyer) is not a leak. Everything the local code wrote is scanned in full."""
        self.check(MODEL_TEXT_RE.sub('"text":""', text))

    def check_payload(self, payload):
        self.check(canonical_json(payload))
