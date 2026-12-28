"""Notification interface: a content-addressed Message, an Approval bound to that content, and the provider contract.

Vocabulary that is never blurred:
  ACCEPTED   the provider took the request and returned a message id. NOT proof of delivery.
  DELIVERED  the provider (or its callback / status query) reported delivered or read. The only state that is confirmed delivery.
  AMBIGUOUS  the request may or may not have been processed (timeout, dropped connection, 5xx). Never retried automatically.
  FAILED     the provider definitively refused it, or it never left this machine.
  SIMULATED  a dry run or mock: nothing was sent to any real recipient.
"""
import hashlib
import re
from dataclasses import dataclass, field
from typing import Protocol

ACCEPTED, DELIVERED, AMBIGUOUS, FAILED, SIMULATED = "ACCEPTED", "DELIVERED", "AMBIGUOUS", "FAILED", "SIMULATED"

DATA_SYNTHETIC = "synthetic"
DATA_AUTHORIZED = "authorized_real"
DATA_CLASSES = (DATA_SYNTHETIC, DATA_AUTHORIZED)


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Message:
    recipient: str            # normalised 'whatsapp:+<digits>'
    body: str = field(repr=False)
    kind: str                 # 'excel_reconciliation' | 'pdf_comparison' | ...
    data_class: str           # DATA_SYNTHETIC | DATA_AUTHORIZED
    content_sha256: str = ""

    def __post_init__(self):
        if self.data_class not in DATA_CLASSES:
            raise ValueError("data_class must be one of %s" % (DATA_CLASSES,))
        object.__setattr__(self, "content_sha256", sha256_text(self.body))

    @property
    def short_digest(self):
        return self.content_sha256[:12]


@dataclass(frozen=True)
class Approval:
    """A person's explicit approval of THIS content for THIS recipient. A change to either invalidates it."""
    content_sha256: str
    recipient: str
    approved_by: str
    data_class: str

    def covers(self, message):
        return (self.content_sha256 == message.content_sha256 and self.recipient == message.recipient and self.data_class == message.data_class)


def approve(message, digest_prefix, approved_by="operator"):
    """The operator proves they saw the content by quoting at least 12 characters of its digest. Returns an Approval or raises ValueError."""
    p = (digest_prefix or "").strip().lower()
    if len(p) < 12 or not re.fullmatch(r"[0-9a-f]+", p) or not message.content_sha256.startswith(p):
        raise ValueError("the approval digest does not match this exact content")
    return Approval(message.content_sha256, message.recipient, approved_by, message.data_class)


@dataclass
class ProviderResult:
    status: str                         # ACCEPTED | FAILED | AMBIGUOUS | SIMULATED
    provider: str
    message_sid: str = ""
    provider_status: str = ""
    error_code: str = ""
    error: str = ""                     # sanitised: no credentials, identifiers or numbers
    retryable: bool = False             # True only when the provider definitively did NOT process the request (HTTP 429)


class Provider(Protocol):
    name: str
    external: bool                      # True: a request can leave the machine; the duplicate ledger applies

    def send(self, message: Message) -> ProviderResult: ...

    def fetch_status(self, message_sid: str) -> dict: ...


# How far along the provider's own lifecycle a status is. Callbacks and status queries can arrive out of order, so an update is applied only when it is further along.
# 'failed' and 'delivered' share a rank on purpose: whichever terminal answer was recorded first is kept, never flipped by a late, contradictory one.
_STATUS_RANK = {"accepted": 0, "queued": 0, "scheduled": 0, "receiving": 0, "received": 0, "sending": 1, "sent": 2,
                "delivered": 3, "failed": 3, "undelivered": 3, "canceled": 3, "read": 4}


def status_rank(provider_status):
    """-1 for a status this layer does not know (it never outranks a known one)."""
    return _STATUS_RANK.get((provider_status or "").strip().lower(), -1)


def delivery_state(provider_status):
    """Provider status text -> PENDING | SENT | DELIVERED | FAILED | UNKNOWN. 'sent' is handed to the carrier, not delivered."""
    s = (provider_status or "").lower()
    if s in ("delivered", "read"):
        return "DELIVERED"
    if s in ("failed", "undelivered", "canceled"):
        return "FAILED"
    if s == "sent":
        return "SENT"
    if s in ("accepted", "queued", "sending", "scheduled", "receiving", "received"):
        return "PENDING"
    return "UNKNOWN"
