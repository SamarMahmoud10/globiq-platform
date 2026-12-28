"""A secret value that cannot leak through repr(), str(), f-strings, logging or JSON dumps of config objects."""
import re


class Secret:
    """Wraps a credential. The only way to read it is `.reveal()`, which only provider code calls at the moment of use."""
    __slots__ = ("_value",)

    def __init__(self, value):
        object.__setattr__(self, "_value", value or "")

    def __setattr__(self, name, value):
        raise AttributeError("Secret is immutable")

    def reveal(self):
        return self._value

    def __bool__(self):
        return bool(self._value)

    def __repr__(self):
        return "Secret(%s)" % ("set" if self._value else "unset")

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("Secret cannot be pickled")

    def __eq__(self, other):
        return isinstance(other, Secret) and self._value == other._value

    def __hash__(self):
        return hash(("Secret", self._value))


# Shapes of credentials this layer handles. Used only to scrub text; they never validate a credential.
TWILIO_SID_RE = re.compile(r"\b(AC|SM|MM|SK|MG|CH|XE)[0-9a-fA-F]{32}\b")
LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
GOOGLE_KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
GENERIC_KEY_RE = re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9_\-]{20,}")
PHONE_RE = re.compile(r"(?<![\w])\+?\d[\d\s().\-]{7,16}\d(?![\w])")
WA_ADDRESS_RE = re.compile(r"whatsapp:\+?\d{6,16}", re.IGNORECASE)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")
BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=\-]{16,}", re.IGNORECASE)
PEM_RE = re.compile(r"-----BEGIN [A-Z ]{0,30}(?:PRIVATE KEY|CERTIFICATE)-----")


def scrub(text, known_secrets=()):
    """Remove credentials, identifiers and phone numbers from free text (error messages, logs). Always returns a str."""
    out = "" if text is None else str(text)
    for s in known_secrets:
        v = s.reveal() if isinstance(s, Secret) else s
        if v and len(v) >= 4:
            out = out.replace(v, "[secret]")
    out = WA_ADDRESS_RE.sub("whatsapp:[number]", out)
    out = TWILIO_SID_RE.sub(lambda m: m.group(1) + "[id]", out)
    out = PEM_RE.sub("[key-block]", out)
    out = JWT_RE.sub("[token]", out)
    out = BEARER_RE.sub("Bearer [token]", out)
    out = GOOGLE_KEY_RE.sub("[api-key]", out)
    out = GENERIC_KEY_RE.sub("[api-key]", out)
    out = LONG_HEX_RE.sub("[hex]", out)
    out = PHONE_RE.sub("[number]", out)
    return out
