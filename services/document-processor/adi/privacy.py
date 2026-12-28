"""Privacy boundary: what may leave this machine, in which shape, and the check that stops everything else.

Building blocks (all local, deterministic, no network):
  * explicit outbound ALLOWLISTS per channel (`CHANNELS`)
  * data minimisation (`minimize`)
  * redaction of free text (`redact_text`)
  * opaque references so identifiers can be replaced by tokens and mapped back only locally (`OpaqueRefs`)
  * placeholder-based assembly, so a template names every value and a missing or extra value is an error (`assemble`)
  * outbound payload validation, the last gate before any provider is called (`validate_outbound`)

This is a data-boundary control, not a prompt-injection detector. Prompt-injection screening belongs to SentinelX (see security_contract.py).
Raw PDF / Excel files never pass this boundary: binary markers, base64 blobs, file paths and workbook cell references are refused for every channel.
"""
import json
import re
from dataclasses import dataclass

from .secret_values import BEARER_RE, GOOGLE_KEY_RE, GENERIC_KEY_RE, JWT_RE, PEM_RE, TWILIO_SID_RE, WA_ADDRESS_RE

CHANNEL_NOTIFICATION = "notification"     # a report to an authorised human recipient (WhatsApp)
CHANNEL_LLM = "llm"                       # an external model provider (not used in ADI-01/02)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
INTL_PHONE_RE = re.compile(r"(?<![\w.])\+\d[\d \-]{7,15}\d(?!\w)")
LONG_DIGITS_RE = re.compile(r"(?<![\d.,])\d{13,}(?![\d])")           # account / card-like runs; amounts with separators are not matched
URL_RE = re.compile(r"(?:\b(?:https?|ftp)://|\bwww\.|\b(?:[a-z0-9-]+\.)+[a-z]{2,}/)\S*", re.IGNORECASE)
CARD_CANDIDATE_RE = re.compile(r"(?<![\w.,])\d(?:[ -]?\d){12,18}(?![\w])")             # 13-19 digits, possibly grouped by spaces or dashes
IBAN_CANDIDATE_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
BASE64_RE = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
WIN_PATH_RE = re.compile(r"(?:\b[A-Za-z]:[\\/]|\\\\[\w.$-]+\\)")
POSIX_PATH_RE = re.compile(r"(?<![\w:])/(?:home|Users|tmp|var|etc|mnt|root)/[^\s]+")
CELL_REF_RE = re.compile(r"[\w ]{1,40}![A-Z]{1,3}[1-9]\d{0,6}\b")
FILE_NAME_RE = re.compile(r"\b[\w\- ().]{1,80}\.(?:xlsx|xlsm|xls|pdf|csv)\b", re.IGNORECASE)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f‪-‮⁦-⁩]")   # control and bidi-override characters
PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")


class OutboundViolation(Exception):
    """The payload must not leave. `codes` lists every rule it broke; the payload itself is never put in the message."""

    def __init__(self, codes):
        self.codes = sorted(set(codes))
        super().__init__("outbound payload refused: %s" % ", ".join(self.codes))


@dataclass(frozen=True)
class ChannelPolicy:
    name: str
    max_chars: int
    allow_file_names: bool
    allow_cell_refs: bool
    allow_free_text_identifiers: bool      # item codes / finding ids in running text
    structured_keys: frozenset             # dict payloads: the ONLY keys allowed to cross (empty = dict payloads refused)
    allow_placeholders: bool = False       # model channel only: a draft sentence may contain {{name}}; the final notification text may never contain one


# Conservative WhatsApp budget: Twilio accepts 1600 characters, but a 1024 limit is quoted for non-template WhatsApp bodies, so the formatter and this gate use 1000.
# The ONLY dictionary keys that may appear in a payload to an external model (ADI-03). Amounts, totals, differences, item names, file names and party names have no key here:
# there is no way to put them in a structured payload. Values are further restricted to closed vocabularies by adi.reflection.vocab.
LLM_PAYLOAD_KEYS = frozenset({
    "task", "language", "workflow", "verification", "currency",
    "facts", "fact_ref", "kind", "mandatory",
    "findings", "finding_ref", "category", "status", "rule_id", "measure", "evidence", "evidence_ref", "listable", "item_ref",
    "counts", "n", "omitted", "placeholders", "allowed_notes", "allowed_tools", "limits", "max_text_claims", "max_text_chars",
    "draft", "sections", "section", "claims", "claim_type", "ref", "text", "human_review_recommended",
    "critique", "verdict", "issues", "issue_code", "severity", "iteration",
    "tool_results", "tool", "ok", "check", "outcome"})

CHANNELS = {
    CHANNEL_NOTIFICATION: ChannelPolicy(CHANNEL_NOTIFICATION, 1000, False, False, True, frozenset()),
    CHANNEL_LLM: ChannelPolicy(CHANNEL_LLM, 6000, False, False, False, LLM_PAYLOAD_KEYS, True),
}


def luhn_valid(digits):
    total, flip = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if flip:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        flip = not flip
    return total % 10 == 0


def iban_valid(candidate):
    """ISO 13616 check: 15-34 characters and the mod-97 checksum. A random item or PO code almost never passes it, a real IBAN always does."""
    s = candidate.replace(" ", "").upper()
    if not 15 <= len(s) <= 34 or not s.isalnum():
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def card_numbers(text):
    return [m for m in CARD_CANDIDATE_RE.finditer(text) if 13 <= len(re.sub(r"\D", "", m.group())) <= 19 and luhn_valid(re.sub(r"\D", "", m.group()))]


def ibans(text):
    return [m for m in IBAN_CANDIDATE_RE.finditer(text) if iban_valid(m.group())]


def redact_text(text):
    """Replace e-mail addresses, phone numbers, long digit runs, credentials and file paths in free text. Amounts such as 1,234.50 are left alone."""
    s = "" if text is None else str(text)
    s = CONTROL_RE.sub("", s)
    s = EMAIL_RE.sub("[email]", s)
    s = WA_ADDRESS_RE.sub("[number]", s)
    s = INTL_PHONE_RE.sub("[number]", s)
    s = PEM_RE.sub("[key-block]", s)
    s = JWT_RE.sub("[token]", s)
    s = BEARER_RE.sub("Bearer [token]", s)
    s = URL_RE.sub("[link]", s)
    for m in reversed(ibans(s)):
        s = s[: m.start()] + "[iban]" + s[m.end():]
    for m in reversed(card_numbers(s)):
        s = s[: m.start()] + "[number]" + s[m.end():]
    s = TWILIO_SID_RE.sub("[id]", s)
    s = GOOGLE_KEY_RE.sub("[api-key]", s)
    s = GENERIC_KEY_RE.sub("[api-key]", s)
    s = LONG_DIGITS_RE.sub("[number]", s)
    s = WIN_PATH_RE.sub("[path]", s)
    s = POSIX_PATH_RE.sub("[path]", s)
    return s


def single_line(text, limit=60):
    """A value taken from a workbook, made safe for a one-line message: no control characters, collapsed whitespace, bounded length."""
    s = re.sub(r"\s+", " ", CONTROL_RE.sub("", "" if text is None else str(text))).strip()
    s = s.replace("{{", "{ {").replace("}}", "} }")          # a cell value can never inject a placeholder
    if len(s) <= limit:
        return s
    cut = s[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 2:                                   # end on a whole word when that loses less than half the room
        cut = cut[:space]
    return cut.rstrip(" ,;:-(/&") + "…"


def minimize(payload, allowed_keys):
    """Keep only allowlisted keys of a dict, recursively through nested dicts and lists. Anything else is dropped, never masked."""
    if isinstance(payload, dict):
        return {k: minimize(v, allowed_keys) for k, v in payload.items() if k in allowed_keys}
    if isinstance(payload, (list, tuple)):
        return [minimize(v, allowed_keys) for v in payload]
    return payload


class OpaqueRefs:
    """Stable, meaningless tokens for identifiers (ITEM-001, DOC-A ...). The reverse map exists only in this object, on this machine; it is never part of a payload."""

    def __init__(self):
        self._fwd, self._rev, self._count = {}, {}, {}

    def ref(self, kind, value):
        key = (kind, str(value))
        if key not in self._fwd:
            n = self._count.get(kind, 0) + 1
            self._count[kind] = n
            token = "%s-%03d" % (kind.upper(), n)
            self._fwd[key], self._rev[token] = token, str(value)
        return self._fwd[key]

    def resolve(self, token):
        return self._rev.get(token)

    def __len__(self):
        return len(self._fwd)


def placeholders_in(template):
    return [m.group(1) for m in PLACEHOLDER_RE.finditer(template)]


def assemble(template, values):
    """Fill `{{name}}` placeholders. Every placeholder must have a value and every value must be used: a template and its data can never silently disagree.
    Values are inserted verbatim (they are produced by local code from verified results) and are never re-scanned for placeholders."""
    names = placeholders_in(template)
    missing = sorted(set(names) - set(values))
    unused = sorted(set(values) - set(names))
    if missing or unused:
        raise ValueError("placeholder mismatch: missing=%s unused=%s" % (missing, unused))
    return PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]), template)


def _texts(payload):
    if isinstance(payload, str):
        yield payload
    elif isinstance(payload, bytes):
        yield payload.decode("latin-1")
    elif isinstance(payload, dict):
        for k, v in payload.items():
            yield str(k)
            yield from _texts(v)
    elif isinstance(payload, (list, tuple)):
        for v in payload:
            yield from _texts(v)
    elif payload is not None:
        yield str(payload)


def _dict_keys(payload):
    if isinstance(payload, dict):
        for k, v in payload.items():
            yield k
            yield from _dict_keys(v)
    elif isinstance(payload, (list, tuple)):
        for v in payload:
            yield from _dict_keys(v)


def violations(payload, channel):
    """All rule codes the payload breaks for this channel (empty list = allowed)."""
    pol = CHANNELS.get(channel)
    if pol is None:
        return ["UNKNOWN_CHANNEL"]
    codes = []
    if isinstance(payload, bytes):
        codes.append("RAW_BYTES")
    if isinstance(payload, dict):
        if not pol.structured_keys:
            codes.append("STRUCTURED_PAYLOAD_NOT_ALLOWED")
        else:
            extra = {k for k in _dict_keys(payload) if k not in pol.structured_keys}
            if extra:
                codes.append("KEY_NOT_ALLOWLISTED")
    text_total = 0
    for t in _texts(payload):
        text_total += len(t)
        if t.startswith("%PDF") or t.startswith("PK\x03\x04") or "\x00" in t:
            codes.append("RAW_FILE_CONTENT")
        if BASE64_RE.search(t):
            codes.append("ENCODED_BLOB")
        if WIN_PATH_RE.search(t) or POSIX_PATH_RE.search(t):
            codes.append("FILE_PATH")
        if TWILIO_SID_RE.search(t) or GOOGLE_KEY_RE.search(t) or GENERIC_KEY_RE.search(t) or JWT_RE.search(t) or BEARER_RE.search(t) or PEM_RE.search(t):
            codes.append("CREDENTIAL_SHAPE")
        if URL_RE.search(t):
            codes.append("URL")
        if ibans(t):
            codes.append("BANK_ACCOUNT_IBAN")
        if card_numbers(t):
            codes.append("CARD_NUMBER")
        if EMAIL_RE.search(t):
            codes.append("EMAIL_ADDRESS")
        if INTL_PHONE_RE.search(t) or WA_ADDRESS_RE.search(t):
            codes.append("PHONE_NUMBER")
        if LONG_DIGITS_RE.search(t):
            codes.append("LONG_DIGIT_RUN")
        if CONTROL_RE.search(t):
            codes.append("CONTROL_CHARACTER")
        if PLACEHOLDER_RE.search(t) and not pol.allow_placeholders:
            codes.append("UNRESOLVED_PLACEHOLDER")
        if not pol.allow_cell_refs and CELL_REF_RE.search(t):
            codes.append("SOURCE_CELL_REFERENCE")
        if not pol.allow_file_names and FILE_NAME_RE.search(t):
            codes.append("FILE_NAME")
    if text_total > pol.max_chars:
        codes.append("TOO_LONG")
    return sorted(set(codes))


def validate_outbound(payload, channel):
    """The last gate before a provider call. Raises OutboundViolation; returns None when the payload may leave."""
    found = violations(payload, channel)
    if found:
        raise OutboundViolation(found)


def digest_of_text(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
