"""Delivery reliability review: interrupted sends and operator resolution."""
import unittest

from adi.notifications import ACCEPTED, AMBIGUOUS, MockProvider
from adi.notifications import ledger as L
from adi.notifications import service as S
from adi.tests.test_notifications import ServiceBase, msg



class InterruptedProvider(MockProvider):
    """The operator presses Ctrl+C while the request is in flight."""

    def send(self, message):
        self.outbox.append((message.recipient, message.body))
        raise KeyboardInterrupt()


class InterruptedSendTests(ServiceBase):
    def test_ctrl_c_during_a_send_leaves_an_ambiguous_blocking_entry_and_still_propagates(self):
        s = self.make(InterruptedProvider())
        m = msg()
        with self.assertRaises(KeyboardInterrupt):
            s.send(m, self.ok(m))
        entry = s.ledger.all()[0]
        self.assertEqual((entry["state"], entry["error_code"]), (AMBIGUOUS, "INTERRUPTED"))
        again = s.send(m, self.ok(m))
        self.assertEqual(again.status, S.DUPLICATE_BLOCKED)                 # the message may exist: never sent again on its own
        self.assertEqual(len(self.provider.outbox), 1)

    def test_a_claim_left_behind_by_a_killed_process_can_be_resolved(self):
        s = self.make()
        m = msg()
        key = L.send_key(self.provider.name, m.recipient, m.content_sha256)
        s.ledger.claim(key, self.provider.name, m.recipient, m.content_sha256, m.data_class, m.kind)      # the process died right after the claim
        self.assertEqual(s.send(m, self.ok(m)).status, S.DUPLICATE_BLOCKED)
        with self.assertRaises(ValueError) as e:
            s.refresh_status(key)
        self.assertIn("resolve", str(e.exception))
        self.assertEqual(s.resolve(key, sent=False)["state"], L.OPERATOR_NOT_SENT)
        self.assertEqual(s.send(m, self.ok(m)).status, ACCEPTED)             # a deliberate new send after the operator checked the console

    def test_resolve_sent_keeps_blocking(self):
        s = self.make()
        m = msg()
        key = L.send_key(self.provider.name, m.recipient, m.content_sha256)
        s.ledger.claim(key, self.provider.name, m.recipient, m.content_sha256, m.data_class, m.kind)
        self.assertEqual(s.resolve(key, sent=True)["state"], L.OPERATOR_SENT)
        self.assertEqual(s.send(m, self.ok(m)).status, S.DUPLICATE_BLOCKED)

    def test_an_accepted_but_unconfirmed_message_can_be_reopened_by_the_operator(self):
        s = self.make()
        m = msg()
        out = s.send(m, self.ok(m))
        self.assertEqual(out.status, ACCEPTED)
        self.assertEqual(s.resolve(out.ledger_key, sent=False)["state"], L.OPERATOR_NOT_SENT)

    def test_settled_entries_cannot_be_resolved(self):
        s = self.make()
        m = msg()
        out = s.send(m, self.ok(m))
        s.ledger.update(out.ledger_key, state="DELIVERED")
        with self.assertRaises(ValueError):
            s.resolve(out.ledger_key, sent=False)
        s.ledger.update(out.ledger_key, state="FAILED")
        with self.assertRaises(ValueError):
            s.resolve(out.ledger_key, sent=False)

    def test_an_unwritable_ledger_after_an_answer_still_reports_the_message_id(self):
        s = self.make()
        m = msg()
        original = s.ledger.update

        def broken(key, **fields):
            raise OSError("disk full")
        s.ledger.update = broken
        out = s.send(m, self.ok(m))
        s.ledger.update = original
        self.assertEqual(out.status, ACCEPTED)
        self.assertTrue(out.message_sid)
        self.assertIn("WARNING", out.detail)
        self.assertEqual(s.ledger.get(out.ledger_key)["state"], L.ATTEMPTING)  # still blocking
        self.assertEqual(s.send(m, self.ok(m)).status, S.DUPLICATE_BLOCKED)


if __name__ == "__main__":
    unittest.main()
