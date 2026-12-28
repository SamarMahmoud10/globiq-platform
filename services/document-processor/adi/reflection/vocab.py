"""Closed vocabularies for everything that is sent to a model.

A payload is not safe because it is JSON. Every leaf of every outbound payload must be a boolean, a small integer, or a string that matches the shape its KEY allows: an enumeration
word, an opaque reference (FND-001, EVD-001), a placeholder name or a language code. The only free-text key is `text`, which can only come from a draft that already passed the
local claim validator. Anything else (a sentence, a name, a number with a decimal point, a file name, a cell reference) is refused, whatever its content.
"""
import re

from ..privacy import LLM_PAYLOAD_KEYS, OutboundViolation

ENUM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,48}$")
RULE_RE = re.compile(r"^[A-Z]{1,3}(?:-[A-Z0-9]{1,10}){1,3}$")
SHAPES = {"finding_ref": re.compile(r"^FND-\d{3,4}$"), "evidence_ref": re.compile(r"^EVD-\d{3,4}$"), "item_ref": re.compile(r"^ITEM-\d{3,4}$"),
          "rule_id": RULE_RE, "language": re.compile(r"^(en|ar)$"), "currency": re.compile(r"^[A-Z]{3}$")}
REF_VALUE = re.compile(r"^(?:FND-\d{3,4}|[A-Za-z][A-Za-z0-9_]{1,48})$")        # a claim's `ref`: a finding reference, a fact name or a note code
FREE_TEXT_KEYS = frozenset({"text"})
LIST_OF_ENUMS = frozenset({"placeholders", "allowed_notes", "allowed_tools"})
MAX_INT = 100000


def _fail(code):
    raise OutboundViolation([code])


def _leaf(key, value):
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int):
        if not 0 <= value <= MAX_INT:
            _fail("NUMBER_OUT_OF_RANGE")
        return
    if not isinstance(value, str):
        _fail("OPEN_VOCABULARY")                      # floats, decimals and anything else numeric: amounts have no place in a payload
    if key in FREE_TEXT_KEYS:
        return
    shape = SHAPES.get(key) or (REF_VALUE if key == "ref" else ENUM_RE)
    if not shape.match(value):
        _fail("OPEN_VOCABULARY")


def validate_payload(payload):
    """Raises OutboundViolation(OPEN_VOCABULARY | KEY_NOT_ALLOWLISTED | NUMBER_OUT_OF_RANGE) when any key or leaf is outside the closed vocabulary."""
    def walk(node, key):
        if isinstance(node, dict):
            for k, v in node.items():
                if k not in LLM_PAYLOAD_KEYS:
                    _fail("KEY_NOT_ALLOWLISTED")
                walk(v, k)
        elif isinstance(node, (list, tuple)):
            for v in node:
                if isinstance(v, (dict, list, tuple)):
                    walk(v, key)
                elif key in LIST_OF_ENUMS or key in ("ref",):
                    _leaf("ref" if key == "ref" else key, v)
                else:
                    _leaf(key, v)
        else:
            _leaf(key, node)
    if not isinstance(payload, dict):
        _fail("STRUCTURED_PAYLOAD_REQUIRED")
    walk(payload, None)
