"""Test support: a hard no-network guard, a fake Twilio client and a configuration builder with obviously fake credentials."""
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from adi.config import load_config

FAKE_SID = "AC" + "0" * 32
FAKE_TOKEN = "dummy-token-not-real-0001"
TO = "whatsapp:+96550000001"
FROM = "whatsapp:+14155238886"


class NetworkAttempt(AssertionError):
    pass


def _blocked(*args, **kwargs):
    raise NetworkAttempt("a test tried to open a network connection")


class NoNetworkTestCase(unittest.TestCase):
    """Every socket connect / DNS lookup raises. A test that reaches the network fails instead of sending anything."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)
        for target in ("socket.socket.connect", "socket.socket.connect_ex", "socket.create_connection", "socket.getaddrinfo"):
            p = mock.patch(target, _blocked)
            p.start()
            self.addCleanup(p.stop)

    def env(self, **over):
        base = {"NOTIFICATIONS_ENABLED": "true", "NOTIFICATION_DRY_RUN": "false", "NOTIFICATION_PROVIDER": "mock", "NOTIFICATION_REQUIRE_APPROVAL": "true",
                "TWILIO_ACCOUNT_SID": FAKE_SID, "TWILIO_AUTH_TOKEN": FAKE_TOKEN, "TWILIO_WHATSAPP_FROM": FROM, "TWILIO_WHATSAPP_TO": TO, "GLOBIQ_ADI_STATE_DIR": str(self.state)}
        base.update(over)
        return {k: v for k, v in base.items() if v is not None}

    def config(self, **over):
        return load_config(self.env(**over))


class TwilioRestException(Exception):
    """Same class name and attributes as twilio.base.exceptions.TwilioRestException; the provider classifies by these."""

    def __init__(self, status, msg="", code=None):
        super().__init__(msg)
        self.status, self.msg, self.code = status, msg, code


class FakeTwilioClient:
    """Records every call. `plan` is a list of results or exceptions consumed by messages.create."""

    def __init__(self, plan=None, fetch_status="delivered"):
        self.plan, self.calls, self.fetch_calls, self._fetch_status = list(plan or []), [], [], fetch_status
        self.messages = self._Messages(self)

    class _Messages:
        def __init__(self, outer):
            self.outer = outer

        def create(self, **kw):
            self.outer.calls.append(kw)
            item = self.outer.plan.pop(0) if self.outer.plan else SimpleNamespace(sid="SM" + "1" * 32, status="queued", error_code=None)
            if isinstance(item, Exception):
                raise item
            return item

        def __call__(self, sid):
            outer = self.outer

            class Ctx:
                def fetch(self_inner):
                    outer.fetch_calls.append(sid)
                    return SimpleNamespace(sid=sid, status=outer._fetch_status, error_code=None)
            return Ctx()


def factory_for(client):
    return lambda cfg: client


def without_module(name):
    """Context manager: importing `name` raises ImportError (for example, the twilio SDK is not installed)."""
    return mock.patch.dict(sys.modules, {name: None})
