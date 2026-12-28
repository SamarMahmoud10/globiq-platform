"""Out-of-order and contradictory provider status updates must never move a message backwards."""
import unittest

from adi.notifications import ACCEPTED, AMBIGUOUS, MockProvider, ProviderResult
from adi.notifications import service as S
from adi.notifications.base import status_rank
from adi.notifications.service import twilio_signature
from adi.tests.support import FAKE_TOKEN
from adi.tests.test_notifications import ServiceBase, msg

URL = "https://example.invalid/twilio/status"


class StatusOrderTests(ServiceBase):
    def sent(self):
        s = self.make()
        m = msg()
        out = s.send(m, self.ok(m))
        return s, out

    def callback(self, s, sid, status, code=""):
        params = {"MessageSid": sid, "MessageStatus": status}
        if code:
            params["ErrorCode"] = code
        return s.apply_status_callback(URL, params, twilio_signature(FAKE_TOKEN, URL, params))

    def test_rank_orders_the_provider_lifecycle(self):
        order = ["queued", "sending", "sent", "delivered", "read"]
        self.assertEqual([status_rank(x) for x in order], sorted(status_rank(x) for x in order))
        self.assertEqual(status_rank("failed"), status_rank("delivered"))
        self.assertEqual(status_rank("something-new"), -1)

    def test_late_earlier_statuses_never_move_a_message_backwards(self):
        s, out = self.sent()
        self.assertEqual(self.callback(s, out.message_sid, "sent")["delivery"], "SENT")
        self.assertEqual(self.callback(s, out.message_sid, "queued")["provider_status"], "sent")        # late and ignored
        self.assertEqual(self.callback(s, out.message_sid, "delivered")["state"], "DELIVERED")
        e = self.callback(s, out.message_sid, "sent")
        self.assertEqual((e["state"], e["provider_status"]), ("DELIVERED", "delivered"))
        self.assertEqual(self.callback(s, out.message_sid, "read")["provider_status"], "read")          # genuinely further along

    def test_a_terminal_answer_is_not_flipped_by_a_contradictory_late_one(self):
        s, out = self.sent()
        self.assertEqual(self.callback(s, out.message_sid, "undelivered", "30003")["state"], "FAILED")
        e = self.callback(s, out.message_sid, "delivered")
        self.assertEqual((e["state"], e["provider_status"]), ("FAILED", "undelivered"))
        e = self.callback(s, out.message_sid, "sent")
        self.assertEqual((e["state"], e["delivery"]), ("FAILED", "FAILED"))

    def test_a_failure_after_acceptance_unblocks_a_deliberate_resend(self):
        s, out = self.sent()
        m = msg()
        self.assertEqual(s.send(m, self.ok(m)).status, S.DUPLICATE_BLOCKED)
        self.callback(s, out.message_sid, "failed", "63016")
        self.assertEqual(s.send(m, self.ok(m)).status, ACCEPTED)

    def test_an_unknown_status_never_overwrites_a_known_one(self):
        s, out = self.sent()
        self.callback(s, out.message_sid, "sent")
        e = self.callback(s, out.message_sid, "brand-new-status")
        self.assertEqual(e["provider_status"], "sent")

    def test_an_ambiguous_entry_that_learns_its_id_becomes_accepted(self):
        s = self.make(MockProvider(script=[ProviderResult(AMBIGUOUS, "mock", message_sid="SM" + "7" * 32, error_code="TIMEOUT")]))
        m = msg()
        out = s.send(m, self.ok(m))
        self.assertEqual(out.status, AMBIGUOUS)
        e = self.callback(s, out.message_sid, "queued")
        self.assertEqual(e["state"], "ACCEPTED")


if __name__ == "__main__":
    unittest.main()
