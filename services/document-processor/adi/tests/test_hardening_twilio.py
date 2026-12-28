"""Twilio readiness review: configuration problems are found offline, before any request, and are explained without echoing a value."""
import io
import unittest
from contextlib import redirect_stdout

from adi import __main__ as CLI
from adi.config import ConfigError, live_send_blockers, normalize_whatsapp, twilio_problems
from adi.notifications import FAILED, Message, TwilioWhatsAppProvider
from adi.tests.support import FAKE_SID, FAKE_TOKEN, FROM, TO, FakeTwilioClient, NoNetworkTestCase, factory_for


def codes(problems):
    return [c for c, _ in problems]


class AccountAndNumberChecks(NoNetworkTestCase):
    def test_a_correct_configuration_has_no_problems(self):
        self.assertEqual(twilio_problems(self.config().notifications), [])

    def test_the_account_sid_must_look_like_an_account_sid(self):
        wrong = {"short": "AC123", "api key sid": "SK" + "0" * 32, "message sid": "SM" + "0" * 32, "non hex": "AC" + "z" * 32, "lowercase prefix": "ac" + "0" * 32,
                 "trailing text": FAKE_SID + " extra", "quoted": '"' + FAKE_SID + '"'}
        for label, value in wrong.items():
            problems = twilio_problems(self.config(TWILIO_ACCOUNT_SID=value).notifications)
            self.assertEqual(codes(problems), ["INVALID_ACCOUNT_SID"], label)
            self.assertNotIn(value, " ".join(text for _, text in problems), label)

    def test_missing_credentials_and_numbers_are_named(self):
        n = self.config(TWILIO_AUTH_TOKEN=None, TWILIO_WHATSAPP_TO=None).notifications
        self.assertEqual(codes(twilio_problems(n)), ["MISSING_CREDENTIALS", "MISSING_NUMBERS"])

    def test_sender_and_recipient_must_differ(self):
        n = self.config(TWILIO_WHATSAPP_TO=FROM).notifications
        self.assertEqual(codes(twilio_problems(n)), ["SAME_NUMBER"])

    def test_the_provider_refuses_before_creating_a_client(self):
        client = FakeTwilioClient()
        made = []
        factory = lambda cfg: made.append(1) or client
        for over, code in (({"TWILIO_ACCOUNT_SID": "AC123"}, "INVALID_ACCOUNT_SID"), ({"TWILIO_WHATSAPP_TO": FROM}, "SAME_NUMBER")):
            cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", **over)
            result = TwilioWhatsAppProvider(cfg.notifications, client_factory=factory).send(Message(cfg.notifications.whatsapp_to, "hello", "excel_reconciliation", "synthetic"))
            self.assertEqual((result.status, result.error_code), (FAILED, code))
            self.assertNotIn(FAKE_TOKEN, result.error)
        self.assertEqual((made, client.calls), ([], []))


class WhatsAppAddressFormatTests(NoNetworkTestCase):
    def test_accepted_spellings_become_one_canonical_address(self):
        for raw in ("+14155238886", "whatsapp:+14155238886", "WhatsApp:+14155238886", "whatsapp: +1 (415) 523-8886", " +1 415 523 8886 ", "+1.415.523.8886"):
            self.assertEqual(normalize_whatsapp(raw), "whatsapp:+14155238886", raw)

    def test_numbers_that_are_not_international_are_refused_without_echoing_them(self):
        for raw in ("14155238886", "00 1 415 523 8886", "+0123456789", "+12", "whatsapp:", "tel:+14155238886", "+1415523888612345678", "+1415-abc-8886"):
            with self.assertRaises(ConfigError) as e:
                normalize_whatsapp(raw)
            self.assertNotIn("4155", str(e.exception), raw)

    def test_the_request_carries_both_addresses_in_whatsapp_form_and_nothing_else(self):
        client = FakeTwilioClient()
        cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", TWILIO_WHATSAPP_FROM="+1 415 523 8886", TWILIO_WHATSAPP_TO="+965 5000 0001")
        TwilioWhatsAppProvider(cfg.notifications, client_factory=factory_for(client)).send(Message(cfg.notifications.whatsapp_to, "hello", "excel_reconciliation", "synthetic"))
        self.assertEqual(client.calls, [{"from_": "whatsapp:+14155238886", "to": "whatsapp:+96550000001", "body": "hello"}])


class ConfigCommandReadinessTests(NoNetworkTestCase):
    def run_config(self, **over):
        env = self.env(**over)
        out = io.StringIO()
        saved = CLI._env
        CLI._env = lambda args: env
        try:
            with redirect_stdout(out):
                code = CLI.main(["config"])
        finally:
            CLI._env = saved
        return code, out.getvalue()

    def test_defaults_name_every_blocker(self):
        code, out = self.run_config(NOTIFICATIONS_ENABLED=None, NOTIFICATION_DRY_RUN=None, NOTIFICATION_PROVIDER=None, TWILIO_ACCOUNT_SID=None, TWILIO_AUTH_TOKEN=None,
                                    TWILIO_WHATSAPP_FROM=None, TWILIO_WHATSAPP_TO=None)
        self.assertEqual(code, CLI.EXIT_OK)
        for c in ("NOTIFICATIONS_DISABLED", "DRY_RUN", "PROVIDER", "MISSING_CREDENTIALS", "MISSING_NUMBERS"):
            self.assertIn(c, out)
        self.assertIn("no live send is possible", out)

    def test_a_complete_live_configuration_is_reported_as_configured_but_not_sent(self):
        code, out = self.run_config(NOTIFICATION_PROVIDER="twilio_whatsapp", TWILIO_WHATSAPP_FROM=FROM)
        self.assertIn("LIVE SEND CONFIGURED", out)
        self.assertIn("nothing has been sent", out)
        self.assertEqual(live_send_blockers(self.config(NOTIFICATION_PROVIDER="twilio_whatsapp")), [])

    def test_the_command_never_prints_a_credential_or_a_full_number(self):
        _, out = self.run_config(NOTIFICATION_PROVIDER="twilio_whatsapp")
        for secret in (FAKE_SID, FAKE_TOKEN, "96550000001", "14155238886"):
            self.assertNotIn(secret, out)

    def test_a_malformed_account_sid_is_reported_by_the_command(self):
        _, out = self.run_config(NOTIFICATION_PROVIDER="twilio_whatsapp", TWILIO_ACCOUNT_SID="SK" + "0" * 32)
        self.assertIn("INVALID_ACCOUNT_SID", out)
        self.assertIn("no live send is possible", out)
        self.assertNotIn("SK" + "0" * 32, out)


if __name__ == "__main__":
    unittest.main()
