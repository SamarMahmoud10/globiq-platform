import sys
import unittest
from types import SimpleNamespace

from adi.notifications import (ACCEPTED, AMBIGUOUS, DELIVERED, FAILED, SIMULATED, DryRunProvider, Ledger, Message, MockProvider, NotificationService, ProviderResult,
                               TwilioWhatsAppProvider, approve, delivery_state, select_provider, verify_twilio_signature)
from adi.notifications import service as S
from adi.notifications.service import twilio_signature
from adi.tests.support import FAKE_SID, FAKE_TOKEN, FROM, TO, FakeTwilioClient, NoNetworkTestCase, TwilioRestException, factory_for, without_module

BODY = "*Globiq | Excel Reconciliation*\nItems: 97 fully matched\nRef a4c3b0165d91"


def msg(body=BODY, to=TO, data="synthetic"):
    return Message(recipient=to, body=body, kind="excel_reconciliation", data_class=data)


class ServiceBase(NoNetworkTestCase):
    def make(self, provider=None, **over):
        cfg = self.config(**over)
        self.sleeps = []
        self.provider = provider or MockProvider()
        self.service = NotificationService(cfg, self.provider, Ledger(cfg.state_dir), sleep=self.sleeps.append)
        return self.service

    def ok(self, m):
        return approve(m, m.content_sha256[:12])


class PolicyTests(ServiceBase):
    def test_disabled_notifications_send_nothing(self):
        s = self.make(NOTIFICATIONS_ENABLED="false")
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual(out.status, S.SKIPPED_DISABLED)
        self.assertEqual(self.provider.outbox, [])

    def test_unauthorised_recipient_is_refused_before_the_provider(self):
        s = self.make()
        other = msg(to="whatsapp:+96550000099")
        out = s.send(other, approve(other, other.content_sha256[:12]))
        self.assertEqual(out.status, S.REFUSED_RECIPIENT)
        self.assertEqual(self.provider.outbox, [])

    def test_no_authorised_recipient_configured_means_no_send(self):
        s = self.make(TWILIO_WHATSAPP_TO=None)
        self.assertEqual(s.send(msg(), self.ok(msg())).status, S.REFUSED_RECIPIENT)

    def test_approval_is_required_and_bound_to_the_exact_content(self):
        s = self.make()
        self.assertEqual(s.send(msg()).status, S.REFUSED_APPROVAL)
        a = self.ok(msg())
        edited = msg(BODY + "\nExtra line")
        self.assertEqual(s.send(edited, a).status, S.REFUSED_APPROVAL)               # content changed after approval
        self.assertEqual(s.send(msg(data="authorized_real"), a).status, S.REFUSED_APPROVAL)    # data class changed
        self.assertEqual(self.provider.outbox, [])
        self.assertEqual(s.send(msg(), a).status, ACCEPTED)

    def test_approval_needs_the_digest_of_this_content(self):
        for bad in ("", "abc", "0" * 12, msg().content_sha256[:11]):
            with self.assertRaises(ValueError):
                approve(msg(), bad)

    def test_approval_is_not_transferable_between_recipients(self):
        a = self.ok(msg())
        self.assertFalse(a.covers(msg(to="whatsapp:+96550000099")))

    def test_the_outbound_privacy_gate_runs_before_approval_matters(self):
        s = self.make()
        bad = msg("see C:\\Users\\me\\POW-2526.xlsx and a@b.co")
        out = s.send(bad, approve(bad, bad.content_sha256[:12]))
        self.assertEqual(out.status, S.REFUSED_OUTBOUND)
        self.assertIn("FILE_PATH", out.codes)
        self.assertEqual(self.provider.outbox, [])

    def test_approval_requirement_can_be_turned_off_only_by_configuration(self):
        s = self.make(NOTIFICATION_REQUIRE_APPROVAL="false")
        self.assertEqual(s.send(msg()).status, ACCEPTED)


class DryRunTests(ServiceBase):
    def test_dry_run_flag_beats_every_provider_name(self):
        for provider in ("mock", "twilio_whatsapp", "dry_run"):
            p = select_provider(self.config(NOTIFICATION_DRY_RUN="true", NOTIFICATION_PROVIDER=provider))
            self.assertIsInstance(p, DryRunProvider)

    def test_dry_run_renders_and_sends_nothing_and_keeps_no_ledger(self):
        s = self.make(DryRunProvider(), NOTIFICATION_DRY_RUN="true")
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual(out.status, SIMULATED)
        self.assertFalse(out.sent_to_provider)
        self.assertEqual(self.provider.rendered[0]["chars"], len(BODY))
        self.assertEqual(s.ledger.all(), [])
        self.assertEqual(s.send(msg(), self.ok(msg())).status, SIMULATED)             # repeating a dry run is harmless


class DuplicateAndRetryTests(ServiceBase):
    def test_same_content_to_same_recipient_is_sent_once(self):
        s = self.make()
        first = s.send(msg(), self.ok(msg()))
        second = s.send(msg(), self.ok(msg()))
        self.assertEqual((first.status, second.status), (ACCEPTED, S.DUPLICATE_BLOCKED))
        self.assertEqual(len(self.provider.outbox), 1)
        self.assertEqual(second.message_sid, first.message_sid)

    def test_different_content_is_not_a_duplicate(self):
        s = self.make()
        s.send(msg(), self.ok(msg()))
        other = msg(BODY + " v2")
        self.assertEqual(s.send(other, self.ok(other)).status, ACCEPTED)

    def test_message_id_and_provider_acceptance_are_tracked_separately_from_delivery(self):
        s = self.make()
        out = s.send(msg(), self.ok(msg()))
        entry = s.ledger.get(out.ledger_key)
        self.assertTrue(entry["message_sid"].startswith("SM"))
        self.assertEqual(entry["state"], "ACCEPTED")
        self.assertFalse(out.delivery_confirmed)
        self.assertNotIn(BODY, str(entry))                                             # the ledger never stores message text

    def test_rate_limit_is_retried_a_bounded_number_of_times(self):
        limited = ProviderResult(FAILED, "mock", error_code="429", error="rate limited", retryable=True)
        s = self.make(MockProvider([limited, limited, ProviderResult(ACCEPTED, "mock", "SM" + "2" * 32, "queued")]))
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual((out.status, out.attempts), (ACCEPTED, 3))
        self.assertEqual(len(self.sleeps), 2)

    def test_rate_limit_gives_up_after_the_bound(self):
        limited = ProviderResult(FAILED, "mock", error_code="429", error="rate limited", retryable=True)
        s = self.make(MockProvider([limited] * 5))
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual((out.status, out.attempts), (FAILED, S.MAX_SAFE_RETRIES + 1))

    def test_ambiguous_outcome_is_never_retried_and_blocks_a_resend(self):
        s = self.make(MockProvider([ProviderResult(AMBIGUOUS, "mock", error_code="Timeout", error="no answer")]))
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual((out.status, out.attempts), (AMBIGUOUS, 1))
        self.assertEqual(len(self.provider.outbox), 1)
        self.assertEqual(s.send(msg(), self.ok(msg())).status, S.DUPLICATE_BLOCKED)    # blocked until the operator decides
        self.assertEqual(len(self.provider.outbox), 1)

    def test_operator_resolution_of_an_ambiguous_send(self):
        s = self.make(MockProvider([ProviderResult(AMBIGUOUS, "mock", error_code="Timeout")]))
        key = s.send(msg(), self.ok(msg())).ledger_key
        self.assertEqual(s.resolve(key, sent=True)["state"], "OPERATOR_CONFIRMED_SENT")
        self.assertEqual(s.send(msg(), self.ok(msg())).status, S.DUPLICATE_BLOCKED)
        s2 = self.make(MockProvider([ProviderResult(AMBIGUOUS, "mock")]), GLOBIQ_ADI_STATE_DIR=str(self.state / "second"))
        key2 = s2.send(msg(), self.ok(msg())).ledger_key
        s2.resolve(key2, sent=False)
        self.assertEqual(s2.send(msg(), self.ok(msg())).status, ACCEPTED)
        s2.ledger.update(key2, state="DELIVERED")
        with self.assertRaises(ValueError):
            s2.resolve(key2, sent=True)                                                # a settled entry (delivered) is not resolvable

    def test_a_definite_refusal_allows_a_deliberate_new_attempt(self):
        s = self.make(MockProvider([ProviderResult(FAILED, "mock", error_code="63015", error="not joined")]))
        self.assertEqual(s.send(msg(), self.ok(msg())).status, FAILED)
        self.assertEqual(s.send(msg(), self.ok(msg())).status, ACCEPTED)
        self.assertEqual(s.ledger.all()[0]["attempts"], 2)

    def test_a_provider_that_raises_is_recorded_as_ambiguous(self):
        s = self.make(MockProvider([RuntimeError("boom")]))
        self.assertEqual(s.send(msg(), self.ok(msg())).status, AMBIGUOUS)


class StatusTests(ServiceBase):
    def test_status_query_distinguishes_acceptance_from_confirmed_delivery(self):
        s = self.make()
        out = s.send(msg(), self.ok(msg()))
        self.assertEqual(s.ledger.get(out.ledger_key)["state"], "ACCEPTED")
        self.provider.status_by_sid[out.message_sid] = "sent"
        self.assertEqual(s.refresh_status(out.ledger_key)["state"], "ACCEPTED")        # handed to the carrier is still not delivered
        self.provider.status_by_sid[out.message_sid] = "delivered"
        self.assertEqual(s.refresh_status(out.ledger_key)["state"], "DELIVERED")
        self.provider.status_by_sid[out.message_sid] = "queued"
        self.assertEqual(s.refresh_status(out.ledger_key)["state"], "DELIVERED")       # an out-of-order update cannot undo confirmed delivery

    def test_failed_status_reopens_the_key(self):
        s = self.make()
        out = s.send(msg(), self.ok(msg()))
        self.provider.status_by_sid[out.message_sid] = "undelivered"
        self.assertEqual(s.refresh_status(out.ledger_key)["state"], "FAILED")

    def test_an_ambiguous_entry_without_a_message_id_cannot_be_queried(self):
        s = self.make(MockProvider([ProviderResult(AMBIGUOUS, "mock")]))
        key = s.send(msg(), self.ok(msg())).ledger_key
        with self.assertRaises(ValueError):
            s.refresh_status(key)

    def test_delivery_vocabulary(self):
        self.assertEqual([delivery_state(x) for x in ("queued", "sent", "delivered", "read", "undelivered", "weird")], ["PENDING", "SENT", "DELIVERED", "DELIVERED", "FAILED", "UNKNOWN"])


class CallbackTests(ServiceBase):
    URL = "https://example.invalid/adi/status"

    def params(self, sid, status="delivered"):
        return {"MessageSid": sid, "MessageStatus": status, "To": TO}

    def test_signature_algorithm_matches_the_documented_vector(self):
        # Vector from Twilio's security documentation (Request Validator).
        token, url = "12345", "https://mycompany.com/myapp.php?foo=1&bar=2"
        params = {"Digits": "1234", "To": "+18005551212", "From": "+14158675310", "Caller": "+14158675310", "CallSid": "CA1234567890ABCDE"}
        self.assertEqual(twilio_signature(token, url, params), "GvWf1cFY/Q7PnoempGyD5oXAezc=")

    def test_valid_callback_updates_the_ledger_and_forged_ones_do_not(self):
        s = self.make()
        out = s.send(msg(), self.ok(msg()))
        p = self.params(out.message_sid)
        good = twilio_signature(FAKE_TOKEN, self.URL, p)
        self.assertEqual(s.apply_status_callback(self.URL, p, good)["state"], "DELIVERED")
        for bad_sig, params in (("forged", p), ("", p), (good, self.params(out.message_sid, "failed"))):
            with self.assertRaises(PermissionError):
                s.apply_status_callback(self.URL, params, bad_sig)
        self.assertEqual(s.ledger.get(out.ledger_key)["state"], "DELIVERED")

    def test_callback_for_an_unknown_message_is_rejected(self):
        s = self.make()
        p = self.params("SM" + "9" * 32)
        with self.assertRaises(PermissionError):
            s.apply_status_callback(self.URL, p, twilio_signature(FAKE_TOKEN, self.URL, p))

    def test_matches_the_official_sdk_validator_when_it_is_installed(self):
        try:
            from twilio.request_validator import RequestValidator
        except ImportError:
            self.skipTest("twilio SDK not installed in this environment")
        p = self.params("SM" + "1" * 32)
        self.assertTrue(RequestValidator(FAKE_TOKEN).validate(self.URL, p, twilio_signature(FAKE_TOKEN, self.URL, p)))


class TwilioProviderTests(NoNetworkTestCase):
    def provider(self, client, **over):
        return TwilioWhatsAppProvider(self.config(NOTIFICATION_PROVIDER="twilio_whatsapp", **over).notifications, client_factory=factory_for(client))

    def test_success_is_acceptance_not_delivery_and_the_call_is_minimal(self):
        c = FakeTwilioClient()
        r = self.provider(c).send(msg())
        self.assertEqual((r.status, r.provider_status), (ACCEPTED, "queued"))
        self.assertTrue(r.message_sid.startswith("SM"))
        self.assertEqual(c.calls, [{"from_": FROM, "to": TO, "body": BODY}])

    def test_missing_credentials_fail_before_any_client_exists(self):
        made = []
        p = TwilioWhatsAppProvider(self.config(TWILIO_AUTH_TOKEN=None).notifications, client_factory=lambda cfg: made.append(1))
        r = p.send(msg())
        self.assertEqual((r.status, r.error_code, made), (FAILED, "MISSING_CREDENTIALS", []))

    def test_missing_sandbox_numbers_fail_before_any_client_exists(self):
        made = []
        p = TwilioWhatsAppProvider(self.config(TWILIO_WHATSAPP_FROM=None).notifications, client_factory=lambda cfg: made.append(1))
        self.assertEqual(p.send(msg()).error_code, "MISSING_NUMBERS")
        self.assertEqual(made, [])

    def test_sdk_not_installed_is_a_clear_definite_failure(self):
        p = TwilioWhatsAppProvider(self.config().notifications)
        with without_module("twilio"), without_module("twilio.rest"), without_module("twilio.http"), without_module("twilio.http.http_client"):
            r = p.send(msg())
        self.assertEqual((r.status, r.error_code), (FAILED, "SDK_MISSING"))

    def test_definite_http_answers(self):
        cases = ((400, 63015, FAILED, False), (401, 20003, FAILED, False), (429, None, FAILED, True), (500, None, AMBIGUOUS, False), (503, None, AMBIGUOUS, False))
        for http, code, status, retryable in cases:
            r = self.provider(FakeTwilioClient([TwilioRestException(http, "Unable to create record", code)])).send(msg())
            self.assertEqual((r.status, r.retryable), (status, retryable), http)
        r = self.provider(FakeTwilioClient([TwilioRestException(400, "x", 63015)])).send(msg())
        self.assertIn("joined the sandbox", r.error)                                     # the operator is told what to do

    def test_timeouts_and_dropped_connections_are_ambiguous(self):
        for exc in (TimeoutError("read timed out"), ConnectionResetError("reset"), OSError("net down")):
            r = self.provider(FakeTwilioClient([exc])).send(msg())
            self.assertEqual(r.status, AMBIGUOUS, type(exc).__name__)
            self.assertFalse(r.retryable)

    def test_errors_are_sanitised(self):
        leak = "bad %s token %s to %s from +14155238886" % (FAKE_SID, FAKE_TOKEN, TO)
        for client in (FakeTwilioClient([TwilioRestException(400, leak, 21211)]), FakeTwilioClient([RuntimeError(leak)])):
            r = self.provider(client).send(msg())
            for secret in (FAKE_SID, FAKE_TOKEN, "96550000001", "14155238886"):
                self.assertNotIn(secret, r.error)

    def test_failed_status_in_the_response_is_a_failure(self):
        c = FakeTwilioClient([SimpleNamespace(sid="SM" + "3" * 32, status="failed", error_code=63016)])
        self.assertEqual(self.provider(c).send(msg()).status, FAILED)

    def test_response_without_a_message_id_is_ambiguous(self):
        c = FakeTwilioClient([SimpleNamespace(sid="", status="queued", error_code=None)])
        self.assertEqual(self.provider(c).send(msg()).status, AMBIGUOUS)

    def test_fetch_status_uses_the_message_id_only(self):
        c = FakeTwilioClient(fetch_status="delivered")
        self.assertEqual(self.provider(c).fetch_status("SM" + "1" * 32), {"status": "delivered", "error_code": ""})
        self.assertEqual(c.fetch_calls, ["SM" + "1" * 32])

    def test_full_path_through_the_service_with_the_twilio_provider(self):
        c = FakeTwilioClient([TwilioRestException(429, "slow down"), SimpleNamespace(sid="SM" + "4" * 32, status="queued", error_code=None)])
        cfg = self.config(NOTIFICATION_PROVIDER="twilio_whatsapp")
        sleeps = []
        s = NotificationService(cfg, select_provider(cfg, client_factory=factory_for(c)), Ledger(self.state), sleep=sleeps.append)
        out = s.send(msg(), approve(msg(), msg().content_sha256[:12]))
        self.assertEqual((out.status, out.attempts, len(c.calls)), (ACCEPTED, 2, 2))
        self.assertEqual(s.send(msg(), approve(msg(), msg().content_sha256[:12])).status, S.DUPLICATE_BLOCKED)
        self.assertEqual(len(c.calls), 2)


if __name__ == "__main__":
    unittest.main()
