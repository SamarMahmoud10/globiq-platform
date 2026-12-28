"""NotificationService: the policy that sits between a verified report and a provider.

Order of checks (every refusal happens BEFORE any provider is called, and each returns a distinct status):
  disabled -> recipient authorisation -> outbound privacy validation -> approval bound to the content -> dry-run short-circuit -> duplicate claim -> send (safe retry) -> ledger.

Retry policy: only a definite "not processed" answer (HTTP 429) is retried, at most MAX_SAFE_RETRIES times with a short backoff. A timeout, dropped connection or 5xx is AMBIGUOUS
(the message may exist) and is never retried automatically; the entry stays blocking until the operator resolves it. Other 4xx answers are definite failures that need operator action.
"""
import hashlib
import hmac
import base64
import time
from dataclasses import dataclass, field

from ..privacy import CHANNEL_NOTIFICATION, OutboundViolation, validate_outbound
from . import ledger as L
from .base import ACCEPTED, AMBIGUOUS, DELIVERED, FAILED, SIMULATED, delivery_state, status_rank
from .providers import DryRunProvider, MockProvider, TwilioWhatsAppProvider

MAX_SAFE_RETRIES = 2
BACKOFF_S = (1.0, 3.0)
RESOLVABLE = frozenset({L.ATTEMPTING, "AMBIGUOUS", "ACCEPTED"})

# Outcome statuses
SKIPPED_DISABLED = "SKIPPED_DISABLED"
REFUSED_RECIPIENT = "REFUSED_UNAUTHORIZED_RECIPIENT"
REFUSED_OUTBOUND = "REFUSED_OUTBOUND_POLICY"
REFUSED_APPROVAL = "REFUSED_NOT_APPROVED"
DUPLICATE_BLOCKED = "DUPLICATE_BLOCKED"
LEDGER_UNAVAILABLE = "LEDGER_UNAVAILABLE"


@dataclass
class Outcome:
    status: str                         # one of the constants above, or ACCEPTED / AMBIGUOUS / FAILED / SIMULATED / DELIVERED
    detail: str = ""
    provider: str = ""
    message_sid: str = ""
    ledger_key: str = ""
    attempts: int = 0
    codes: list = field(default_factory=list)

    @property
    def sent_to_provider(self):
        return self.status in (ACCEPTED, AMBIGUOUS, DELIVERED)

    @property
    def delivery_confirmed(self):
        return self.status == DELIVERED


def select_provider(config, client_factory=None):
    """DRY_RUN wins over every provider name: with NOTIFICATION_DRY_RUN=true nothing can be sent, whatever NOTIFICATION_PROVIDER says."""
    n = config.notifications
    if n.dry_run or n.provider == "dry_run":
        return DryRunProvider()
    if n.provider == "mock":
        return MockProvider()
    return TwilioWhatsAppProvider(n, client_factory=client_factory)


class NotificationService:
    def __init__(self, config, provider, ledger, sleep=time.sleep):
        self.config, self.provider, self.ledger, self._sleep = config, provider, ledger, sleep

    # ---------------------------------------------------------------- send
    def send(self, message, approval=None):
        n = self.config.notifications
        if not n.enabled:
            return Outcome(SKIPPED_DISABLED, "NOTIFICATIONS_ENABLED is not true; nothing was sent", self.provider.name)
        if not n.whatsapp_to or message.recipient != n.whatsapp_to:
            return Outcome(REFUSED_RECIPIENT, "the recipient is not the authorised recipient (TWILIO_WHATSAPP_TO)", self.provider.name)
        try:
            validate_outbound(message.body, CHANNEL_NOTIFICATION)
        except OutboundViolation as v:
            return Outcome(REFUSED_OUTBOUND, str(v), self.provider.name, codes=v.codes)
        if n.require_approval and not (approval is not None and approval.covers(message)):
            return Outcome(REFUSED_APPROVAL, "no approval covers this exact content, recipient and data class", self.provider.name)
        if not self.provider.external:
            res = self.provider.send(message)
            return Outcome(SIMULATED, "dry run: the message was rendered and NOT sent", self.provider.name, attempts=1)
        key = L.send_key(self.provider.name, message.recipient, message.content_sha256)
        try:
            entry, existing = self.ledger.claim(key, self.provider.name, message.recipient, message.content_sha256, message.data_class, message.kind)
        except (OSError, RuntimeError) as exc:       # without a durable claim there is no duplicate protection: nothing is sent
            return Outcome(LEDGER_UNAVAILABLE, "the local send ledger is not usable (%s); nothing was sent. Check GLOBIQ_ADI_STATE_DIR" % type(exc).__name__, self.provider.name)
        if existing:
            return Outcome(DUPLICATE_BLOCKED, "the same content was already sent to this recipient (state %s%s)" % (
                existing["state"], ", message id " + existing["message_sid"] if existing.get("message_sid") else ""), self.provider.name, existing.get("message_sid", ""), key)
        attempts, result = 0, None
        try:
            while True:
                attempts += 1
                try:
                    result = self.provider.send(message)
                except Exception as exc:                      # a provider must never raise; if one does, the outcome is unknown
                    from .providers import ProviderResult
                    result = ProviderResult(AMBIGUOUS, self.provider.name, error_code=type(exc).__name__, error="provider raised before answering")
                if result.status == FAILED and result.retryable and attempts <= MAX_SAFE_RETRIES:
                    self._sleep(BACKOFF_S[attempts - 1])
                    continue
                break
        except BaseException:                                 # Ctrl+C or a forced exit while the request may be in flight: the message may exist, so the key must not stay "attempting"
            self._record_interruption(key)
            raise
        state = {ACCEPTED: "ACCEPTED", AMBIGUOUS: "AMBIGUOUS", FAILED: "FAILED"}.get(result.status, "AMBIGUOUS")
        detail = {ACCEPTED: "accepted by the provider; this is NOT confirmation of delivery",
                  AMBIGUOUS: "the provider gave no definite answer; the message may have been sent. It will NOT be retried automatically",
                  FAILED: "the provider refused the request: %s" % (result.error or result.error_code)}[state]
        try:
            self.ledger.update(key, state=state, message_sid=result.message_sid, provider_status=result.provider_status, delivery=delivery_state(result.provider_status),
                               error_code=result.error_code, error=result.error)
        except OSError:                                       # the answer is known but could not be written: report it, and the claim stays blocking
            detail += "; WARNING: the local ledger could not be updated, the entry stays ATTEMPTING (resolve it after checking the provider console)"
        return Outcome(state, detail, self.provider.name, result.message_sid, key, attempts, [result.error_code] if result.error_code else [])

    def _record_interruption(self, key):
        try:
            self.ledger.update(key, state="AMBIGUOUS", error_code="INTERRUPTED", error="the send was interrupted before the provider's answer was recorded")
        except Exception:                                     # nothing more can be done here; the ATTEMPTING claim keeps blocking and `resolve` accepts it
            pass

    # ---------------------------------------------------------------- status
    def refresh_status(self, key):
        """Local status query: ask the provider about the stored message id and update the ledger. Returns the updated entry."""
        entry = self.ledger.get(key)
        if not entry:
            raise KeyError("unknown ledger key")
        if not entry.get("message_sid"):
            raise ValueError("this entry has no message id to query (the send never learned one); check the provider console, then use resolve")
        return self._apply_status(entry, self.provider.fetch_status(entry["message_sid"]))

    def _apply_status(self, entry, got):
        status = got.get("status", "")
        d = delivery_state(status)
        state = entry["state"]
        new_rank, old_rank = status_rank(status), status_rank(entry.get("provider_status"))
        if old_rank >= 0 and new_rank <= old_rank:
            return entry                                     # callbacks arrive out of order: a late 'queued' or 'sent', a repeat, or a contradictory terminal answer changes nothing
        if d == "DELIVERED":
            state = "DELIVERED"
        elif d == "FAILED":
            state = "FAILED"
        elif state in ("AMBIGUOUS", ) and entry.get("message_sid"):
            state = "ACCEPTED"
        return self.ledger.update(entry["key"], state=state, provider_status=status, delivery=d, error_code=got.get("error_code") or entry.get("error_code", ""))

    def resolve(self, key, sent):
        """The operator checked the provider console. sent=True blocks any resend; sent=False re-opens the key for a deliberate new send.
        Only an entry whose outcome is not settled can be resolved: ATTEMPTING (the process died or was stopped mid-send), AMBIGUOUS (no definite answer) or ACCEPTED
        (taken by the provider but never confirmed). DELIVERED, FAILED and already-resolved entries are settled."""
        entry = self.ledger.get(key)
        if not entry:
            raise KeyError("unknown ledger key")
        if entry["state"] not in RESOLVABLE:
            raise ValueError("only an ATTEMPTING, AMBIGUOUS or ACCEPTED entry can be resolved by the operator (this one is %s)" % entry["state"])
        return self.ledger.update(key, state=L.OPERATOR_SENT if sent else L.OPERATOR_NOT_SENT)

    # ---------------------------------------------------------------- status callbacks
    def apply_status_callback(self, url, params, signature):
        """Authenticate a Twilio status callback, then apply it. Returns the entry, or raises PermissionError when the signature is wrong or the sid is unknown.
        No HTTP endpoint ships in ADI-02 (a public URL is needed); this is the verified core a later endpoint would call."""
        token = self.config.notifications.twilio_auth_token
        if not token or not verify_twilio_signature(token.reveal(), url, params, signature):
            raise PermissionError("callback signature is not valid")
        entry = self.ledger.find_by_sid(params.get("MessageSid", ""))
        if not entry:
            raise PermissionError("callback refers to a message this ledger did not send")
        return self._apply_status(entry, {"status": params.get("MessageStatus", ""), "error_code": params.get("ErrorCode", "")})


def twilio_signature(auth_token, url, params):
    """Twilio's documented algorithm: HMAC-SHA1 over the full URL followed by each POST parameter name and value sorted by name, base64 encoded."""
    data = url + "".join(k + str(params[k]) for k in sorted(params))
    return base64.b64encode(hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()).decode("ascii")


def verify_twilio_signature(auth_token, url, params, signature):
    return bool(signature) and hmac.compare_digest(twilio_signature(auth_token, url, params), signature)
