"""Privacy gate review: identifiers that a WhatsApp or LLM payload must never carry, checked with checksums so ordinary report numbers are not refused."""
import unittest

from adi import privacy as P
from adi.secret_values import scrub

# Secret-shaped samples are assembled at run time so that no complete token or key header exists as a literal in the repository (the secret scanner would rightly flag it).
JWT = ".".join(["eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0", "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"])
PEM = "-----BEGIN %s-----" % "PRIVATE KEY"
RSA_PEM = "-----BEGIN %s-----" % "RSA PRIVATE KEY"


def found(text, channel=P.CHANNEL_NOTIFICATION):
    return P.violations(text, channel)


class BankAndCardTests(unittest.TestCase):
    def test_real_ibans_are_refused_compact_or_grouped(self):
        for iban in ("KW81CBKU0000000000001234560101", "KW81 CBKU 0000 0000 0000 1234 5601 01", "DE89 3704 0044 0532 0130 00", "GB82WEST12345698765432"):
            self.assertTrue(P.iban_valid(iban), iban)
            self.assertIn("BANK_ACCOUNT_IBAN", found("Pay to %s today" % iban), iban)

    def test_code_shaped_text_that_fails_the_checksum_is_not_an_iban(self):
        for text in ("PO12345678901234", "REG0005ITEM0000001", "XF0001 Amount REG0005", "KW81CBKU0000000000001234560102"):
            self.assertFalse(P.ibans(text), text)
            self.assertNotIn("BANK_ACCOUNT_IBAN", found(text), text)

    def test_card_numbers_are_refused_even_when_grouped(self):
        for card in ("4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111", "5500 0000 0000 0004", "3782 822463 10005"):
            self.assertIn("CARD_NUMBER" if " " in card or "-" in card else "LONG_DIGIT_RUN", found("card %s expires" % card), card)

    def test_grouped_numbers_that_are_not_cards_are_allowed(self):
        for text in ("1 234 567 890 123", "1234 5678 9012 3456", "Qty 12 000 000", "A 18.750 | B 49.000 | +30.250", "gross 1,234,567.890 KWD"):
            self.assertNotIn("CARD_NUMBER", found(text), text)

    def test_luhn(self):
        self.assertTrue(P.luhn_valid("4111111111111111"))
        self.assertFalse(P.luhn_valid("4111111111111112"))


class LinksAndTokensTests(unittest.TestCase):
    def test_links_are_refused(self):
        for text in ("see https://drive.google.com/file/d/abc123/view", "portal www.supplier-portal.com/invoice/55", "open portal.supplier.com/x?id=9", "ftp://host/file"):
            self.assertIn("URL", found(text), text)

    def test_report_text_is_not_mistaken_for_a_link(self):
        for text in ("A 18.750 | B 49.000 | +30.250", "ratio 0.5/1", "REG-0005 and/or REG-0006", "e.g. quantity", "XF-0003 Amount REG-0005: A 18.750", "Invoice <-> Packing Slip"):
            self.assertNotIn("URL", found(text), text)

    def test_tokens_and_key_blocks_are_credential_shaped(self):
        for text in ("Authorization: Bearer abcdefghijklmnop1234", "token " + JWT, PEM, RSA_PEM):
            self.assertIn("CREDENTIAL_SHAPE", found(text), text)

    def test_the_llm_channel_applies_the_same_rules(self):
        for text in ("https://example.test/x", "KW81CBKU0000000000001234560101", JWT):
            self.assertTrue(found(text, P.CHANNEL_LLM), text)
        with self.assertRaises(P.OutboundViolation):
            P.validate_outbound({"task": "summarise", "counts": "see https://example.test/x"}, P.CHANNEL_LLM)

    def test_the_refusal_never_repeats_the_payload(self):
        with self.assertRaises(P.OutboundViolation) as e:
            P.validate_outbound("KW81CBKU0000000000001234560101 and " + JWT, P.CHANNEL_NOTIFICATION)
        for part in ("KW81", "eyJ", "CBKU"):
            self.assertNotIn(part, str(e.exception))


class RedactionTests(unittest.TestCase):
    def test_redact_text_masks_each_kind(self):
        out = P.redact_text("iban KW81 CBKU 0000 0000 0000 1234 5601 01 card 4111 1111 1111 1111 link https://x.test/a token " + JWT + " key " + PEM)
        for leaked in ("KW81", "4111", "x.test", "eyJ", "BEGIN PRIVATE"):
            self.assertNotIn(leaked, out)
        for marker in ("[iban]", "[number]", "[link]", "[token]", "[key-block]"):
            self.assertIn(marker, out)

    def test_redacted_text_passes_the_gate_and_ordinary_numbers_survive(self):
        out = P.redact_text("gross 52.000 KWD, REG-0005 A 18.750 | B 49.000, card 4111 1111 1111 1111")
        self.assertEqual(found(out), [])
        self.assertIn("52.000 KWD", out)
        self.assertIn("A 18.750 | B 49.000", out)

    def test_scrub_removes_tokens_from_error_text(self):
        out = scrub("provider said Bearer abcdefghijklmnop1234 and " + JWT + " " + PEM)
        for leaked in ("abcdefghijklmnop1234", "eyJ", "BEGIN PRIVATE"):
            self.assertNotIn(leaked, out)


if __name__ == "__main__":
    unittest.main()
