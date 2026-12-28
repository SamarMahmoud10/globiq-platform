"""Existing agent result -> deterministic verification -> report -> Message -> notification policy -> (approved) delivery.

This is the whole ADI-02 flow in one place. It contains no business rule of its own: verification and wording live in `reports/`, policy in `notifications/service.py`.
"""
import json
from pathlib import Path

from .config import ConfigError
from .notifications import Ledger, Message, NotificationService, approve, select_provider
from .reports import ReportOptions, excel_report, pdf_report


def load_json(path, limit=64 * 1024 * 1024):
    p = Path(path)
    if not p.is_file() or p.stat().st_size > limit:
        raise ConfigError("cannot read %s as a JSON result" % p.name)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        raise ConfigError("%s is not valid JSON" % p.name)


def build_report(kind, data, options, blobs=None, manual=None):
    """kind: 'excel' | 'pdf'. Raises ReportRefused when deterministic verification fails. `manual` (excel only) compares a hand-reported figure."""
    if kind == "excel":
        return excel_report(data, options, blobs, manual)
    if kind == "pdf":
        return pdf_report(data, options)
    raise ConfigError("kind must be excel or pdf")


def to_message(bundle, config):
    to = config.notifications.whatsapp_to
    if not to:
        raise ConfigError("TWILIO_WHATSAPP_TO is not set; there is no authorised recipient")
    return Message(recipient=to, body=bundle.text, kind=bundle.kind, data_class=bundle.options.data_class)


def make_service(config, client_factory=None, sleep=None):
    import time
    provider = select_provider(config, client_factory=client_factory)
    return NotificationService(config, provider, Ledger(config.state_dir), sleep=sleep or time.sleep)


def service_for_entry(config, entry, client_factory=None):
    """A read-only status query must ask the provider that SENT the message, whatever the dry-run flag says now: a dry-run provider would overwrite the real status."""
    from .notifications import MockProvider, TwilioWhatsAppProvider
    provider = TwilioWhatsAppProvider(config.notifications, client_factory=client_factory) if entry["provider"] == "twilio_whatsapp" else MockProvider()
    return NotificationService(config, provider, Ledger(config.state_dir))


def deliver(bundle, config, approve_digest=None, client_factory=None, sleep=None):
    """Policy-checked delivery of a verified report. Returns (Outcome, service)."""
    service = make_service(config, client_factory, sleep)
    message = to_message(bundle, config)
    approval = None
    if approve_digest:
        approval = approve(message, approve_digest)       # ValueError when the digest is not this exact content
    return service.send(message, approval), service
