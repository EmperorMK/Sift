import unittest

from sift import redact


class RedactTest(unittest.TestCase):
    def test_email_phone_key(self):
        text, counts = redact.redact(
            "mail a.b@example.com or +2348012345678, key sk-abcdefghijklmnopqrstuvwx")
        self.assertIn("[REDACTED:email]", text)
        self.assertIn("[REDACTED:phone]", text)
        self.assertIn("[REDACTED:api_key]", text)
        self.assertNotIn("a.b@example.com", text)
        self.assertEqual(counts["email"], 1)

    def test_card_needs_luhn(self):
        text, counts = redact.redact("card 4111 1111 1111 1111 vs 1234 5678 9012 3456")
        self.assertIn("[REDACTED:card]", text)
        self.assertIn("1234 5678 9012 3456", text)  # fails the Luhn check, left alone
        self.assertEqual(counts.get("card"), 1)

    def test_plain_numbers_survive(self):
        text, counts = redact.redact("Section 15.5.20 of RFC 9110")
        self.assertEqual(text, "Section 15.5.20 of RFC 9110")
        self.assertEqual(counts, {})

    def test_ssn_and_iban(self):
        text, counts = redact.redact("ssn 123-45-6789 iban DE89 3704 0044 0532 0130 00")
        self.assertIn("[REDACTED:ssn]", text)
        self.assertIn("[REDACTED:iban]", text)


if __name__ == "__main__":
    unittest.main()
