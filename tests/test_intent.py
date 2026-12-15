import unittest

from sift import intent


class IntentTest(unittest.TestCase):
    def test_extract_phrasing(self):
        self.assertEqual(intent.detect("extract vendor and total"), ("extract", "vendor and total"))
        self.assertEqual(intent.detect("pull out the dates"), ("extract", "dates"))
        self.assertEqual(intent.detect("get invoice number, amount"), ("extract", "invoice number, amount"))

    def test_audit_phrasing(self):
        self.assertEqual(intent.detect("audit this packet")[0], "audit")
        self.assertEqual(intent.detect("what's missing from these documents?")[0], "audit")

    def test_guard_phrasing(self):
        self.assertEqual(intent.detect("is this document safe to process?")[0], "guard")
        self.assertEqual(intent.detect("anything suspicious in here")[0], "guard")

    def test_prove_needs_json_values(self):
        self.assertEqual(intent.detect('prove {"a": 1, "b": 2}')[0], "prove")
        self.assertEqual(intent.detect("prove it")[0], None)

    def test_state_phrasing(self):
        self.assertEqual(intent.detect("what's the effective SLA penalty cap?"),
                         ("state", "SLA penalty cap"))
        self.assertEqual(intent.detect("what is the current termination notice"), ("state", "termination notice"))

    def test_plain_question_is_not_an_intent(self):
        self.assertEqual(intent.detect("Compare caching between RFC 9110 and 9111"), (None, ""))
        self.assertEqual(intent.as_command("hello there"), None)

    def test_widened_phrasings(self):
        cases = {
            "Can you extract vendor and total from this invoice?": ("extract", "vendor and total"),
            "list the dates": ("extract", "dates"),
            "change payment terms to Net-60": ("edit", ""),
            "redact the emails": ("redact", ""),
            "show me section 15.5.20 of RFC 9110": ("fetch", "15.5.20"),
            "is this document safe to process?": ("guard", ""),
            "what's the effective SLA penalty cap?": ("state", "SLA penalty cap"),
            "which amendment supersedes the MSA?": ("state", "amendment supersedes the MSA"),
            "do these numbers add up?": (None, ""),
        }
        for text, expected in cases.items():
            self.assertEqual(intent.detect(text), expected, text)

    def test_filler_words_are_ignored(self):
        self.assertEqual(intent.detect("hey please audit this")[0], "audit")
        self.assertEqual(intent.normalize("  OK can you  change it"), "change it")

    def test_edit_instruction(self):
        self.assertTrue(intent.is_edit_instruction("change payment terms to Net-60"))
        self.assertTrue(intent.is_edit_instruction("update the throughput to 500"))
        self.assertFalse(intent.is_edit_instruction("what is the throughput?"))


if __name__ == "__main__":
    unittest.main()
