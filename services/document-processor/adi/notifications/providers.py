"""Mock, dry-run and Twilio WhatsApp providers.

Twilio notes (verified against Twilio's documentation while building this):
  * the sandbox only reaches numbers that joined it (error 63015) and free-form text needs an inbound message from that number in the last 24 hours (error 63016);
  * the Messages API accepts up to 1600 characters (error 21617 beyond); this layer stays under 1000;
  * a created message returns status queued/accepted - acceptance, not delivery.
The SDK is imported only when a real send is attempted, with a bounded HTTP timeout and NO automatic SDK retries.
"""
from ..config import ConfigError
from ..secret_values import scrub
from .base import ACCEPTED, AMBIGUOUS, FAILED, SIMULATED, ProviderResult

# Twilio error codes that mean "the operator must act"; they are definitive failures, never retried.
KNOWN_TWILIO_HINTS = {
    "63015": "the recipient has not joined the sandbox (send the join phrase from that phone)",
    "63016": "outside the 24-hour window for free-form messages (send any message from the recipient to the sandbox number first)",
    "21617": "the message body is too long",
    "21211": "the recipient number is not valid",
    "20003": "authentication failed (check the account SID and auth token)",
    "21608": "the recipient is not verified for this trial account",
}


class MockProvider:
    """In-memory provider for development and tests. `script` is a list of ProviderResult (or exceptions) returned in order; default is an accepted message."""
    name, external = "mock", True

    def __init__(self, script=None):
        self.outbox, self.script, self.status_by_sid = [], list(script or []), {}

    def send(self, message):
        self.outbox.append((message.recipient, message.body))
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        sid = "SM%032x" % len(self.outbox)
        self.status_by_sid[sid] = "queued"
        return ProviderResult(ACCEPTED, self.name, message_sid=sid, provider_status="queued")

    def fetch_status(self, message_sid):
        return {"status": self.status_by_sid.get(message_sid, "unknown"), "error_code": ""}


class DryRunProvider:
    """Renders what WOULD be sent and sends nothing. Never touches the network or the duplicate ledger."""
    name, external = "dry_run", False

    def __init__(self):
        self.rendered = []

    def send(self, message):
        self.rendered.append({"to": message.recipient, "chars": len(message.body), "sha256": message.content_sha256})
        return ProviderResult(SIMULATED, self.name, provider_status="not_sent_dry_run")

    def fetch_status(self, message_sid):
        return {"status": "not_sent_dry_run", "error_code": ""}


class TwilioWhatsAppProvider:
    name, external = "twilio_whatsapp", True

    def __init__(self, config, client_factory=None):
        self.cfg = config
        self._client_factory = client_factory
        self._client = None

    def _secrets(self):
        return [self.cfg.twilio_account_sid, self.cfg.twilio_auth_token]

    def preflight(self):
        """Why a send cannot start (nothing leaves the machine), or None."""
        c = self.cfg
        if not (c.twilio_account_sid and c.twilio_auth_token):
            return "MISSING_CREDENTIALS", "TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN must both be set"
        if not c.whatsapp_from or not c.whatsapp_to:
            return "MISSING_NUMBERS", "TWILIO_WHATSAPP_FROM and TWILIO_WHATSAPP_TO must both be set"
        return None

    def _client_obj(self):
        if self._client is None:
            if self._client_factory:
                self._client = self._client_factory(self.cfg)
            else:
                from twilio.http.http_client import TwilioHttpClient     # official Twilio Python SDK, imported lazily
                from twilio.rest import Client
                http = TwilioHttpClient(timeout=self.cfg.timeout_seconds)    # bounded; max_retries stays None: the SDK never retries on its own
                self._client = Client(self.cfg.twilio_account_sid.reveal(), self.cfg.twilio_auth_token.reveal(), http_client=http)
        return self._client

    def _clean(self, exc):
        return scrub(getattr(exc, "msg", None) or str(exc), self._secrets())[:240]

    def send(self, message):
        problem = self.preflight()
        if problem:
            return ProviderResult(FAILED, self.name, error_code=problem[0], error=problem[1])
        try:
            client = self._client_obj()
        except ImportError:
            return ProviderResult(FAILED, self.name, error_code="SDK_MISSING", error="the twilio package is not installed (pip install twilio)")
        except Exception as exc:
            return ProviderResult(FAILED, self.name, error_code="CLIENT_INIT_FAILED", error=self._clean(exc))
        try:
            created = client.messages.create(from_=self.cfg.whatsapp_from, to=message.recipient, body=message.body)
        except Exception as exc:
            return self._classify(exc)
        sid, status = getattr(created, "sid", "") or "", getattr(created, "status", "") or ""
        code = getattr(created, "error_code", None)
        if not sid:
            return ProviderResult(AMBIGUOUS, self.name, error_code="NO_MESSAGE_ID", error="the provider answered without a message id")
        if status in ("failed", "undelivered", "canceled"):
            return ProviderResult(FAILED, self.name, message_sid=sid, provider_status=status, error_code=str(code or ""))
        return ProviderResult(ACCEPTED, self.name, message_sid=sid, provider_status=status or "accepted")

    def _classify(self, exc):
        """HTTP answer from Twilio -> a definite outcome. Anything without a definite answer (timeout, reset, 5xx) is AMBIGUOUS: the message may exist."""
        http = getattr(exc, "status", None)
        code = str(getattr(exc, "code", "") or "")
        if type(exc).__name__ == "TwilioRestException" and isinstance(http, int):
            hint = KNOWN_TWILIO_HINTS.get(code, "")
            text = (self._clean(exc) + (" | " + hint if hint else ""))[:300]
            if http == 429:
                return ProviderResult(FAILED, self.name, error_code=code or "429", error=text, retryable=True)
            if 400 <= http < 500:
                return ProviderResult(FAILED, self.name, error_code=code or str(http), error=text)
            return ProviderResult(AMBIGUOUS, self.name, error_code=code or str(http), error=text)
        return ProviderResult(AMBIGUOUS, self.name, error_code=type(exc).__name__, error="no definite answer from the provider: " + self._clean(exc))

    def fetch_status(self, message_sid):
        problem = self.preflight()
        if problem:
            raise ConfigError(problem[1])
        got = self._client_obj().messages(message_sid).fetch()
        return {"status": getattr(got, "status", "") or "", "error_code": str(getattr(got, "error_code", "") or "")}
