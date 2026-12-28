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


class FakeGeminiClient:
    """A stand-in for google.genai.Client with the real call shape: models.generate_content(model=, contents=, config=). Every request is recorded.
    `plan` items: an Exception (raised), a str (a text answer), a dict {"text":..., "calls":[(name, args)], "usage":(in, out, total)} or a callable(request_record) returning one of those."""

    def __init__(self, plan=None):
        self.plan, self.requests = list(plan or []), []
        outer = self

        class Models:
            def generate_content(self, model, contents, config=None):
                rec = {"model": model, "contents": contents, "config": config}
                outer.requests.append(rec)
                item = outer.plan.pop(0) if outer.plan else "{}"
                if callable(item):
                    item = item(rec)
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, str):
                    item = {"text": item}
                u = item.get("usage", (11, 7, 18))
                calls = [SimpleNamespace(name=n, args=a) for n, a in item.get("calls", [])]
                um = SimpleNamespace(prompt_token_count=u[0], candidates_token_count=u[1], total_token_count=u[2], thoughts_token_count=None) if u else None
                return SimpleNamespace(text=item.get("text"), function_calls=calls or None, usage_metadata=um)
        self.models = Models()


class HttpError(Exception):
    def __init__(self, code, msg="provider said no"):
        super().__init__(msg)
        self.code = code


from adi.evaluation.mock_llm import ScriptedLLM  # noqa: E402,F401  (shared with the evaluation harness)
