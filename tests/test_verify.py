import json
import os
import tempfile
import unittest

from sift import verify

RFC = """\
RFC 9110              HTTP Semantics                 June 2022

15.5.20.  Misdirected Request

   The 421 (Misdirected Request) status code indicates that the request was
   directed at a server that is not able to produce an authoritative
   response for the target URI. A client MUST NOT repeat the request on a
   different connection unless it has a good reason.

   A receiver SHOULD send an ACK frame after receiving at least two ack-
   eliciting packets.
"""


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "rfc9110.txt"), "w") as f:
            f.write(RFC)

    def test_norm_joins_hard_wrapped_hyphen(self):
        self.assertEqual(verify.norm("ack-\neliciting"), "ack-eliciting")

    def test_section_exists(self):
        self.assertTrue(verify.section_exists(RFC, "15.5.20"))
        self.assertFalse(verify.section_exists(RFC, "99.1"))

    def test_quote_exists_with_line_wrap(self):
        quote = "A receiver SHOULD send an ACK frame after receiving at least two ack-eliciting packets."
        self.assertTrue(verify.quote_exists(RFC, quote))

    def test_quote_missing(self):
        self.assertFalse(verify.quote_exists(RFC, "this sentence is not in the document"))

    def test_rfc_file(self):
        self.assertTrue(verify.rfc_file(self.dir, "RFC 9110"))
        self.assertIsNone(verify.rfc_file(self.dir, "RFC 9999"))

    def test_verify_pass_and_fail(self):
        answer = {"answers": [
            {"id": 1, "citations": [
                {"rfc": "RFC 9110", "section": "15.5.20",
                 "quote": "The 421 (Misdirected Request) status code indicates that the request was directed at a server"},
            ]},
            {"id": 2, "citations": [
                {"rfc": "RFC 9110", "section": "15.5.20", "quote": "not in the document at all"},
            ]},
        ]}
        results = list(verify.verify(self.dir, answer))
        self.assertEqual(results[0][3], "PASS")
        self.assertEqual(results[1][3], "FAIL")
        self.assertIn("quote-not-found", results[1][4])


    def test_attached_document_citations_are_checked_not_failed(self):
        answer = {"answers": [{"id": 1, "citations": [
            {"rfc": "msa.docx", "section": "", "quote": "Payment terms are Net-30"}]}]}
        rows = list(verify.verify(self.dir if hasattr(self, "dir") else ".", answer,
                                  extra_documents=[("msa.docx", "The MSA says: Payment terms are Net-30 days.")]))
        self.assertEqual(rows[0][3], "PASS")
        rows = list(verify.verify(".", {"answers": [{"id": 1, "citations": [
            {"rfc": "msa.docx", "section": "", "quote": "Net-90"}]}]},
            extra_documents=[("msa.docx", "Payment terms are Net-30 days.")]))
        self.assertEqual(rows[0][3], "FAIL")
        self.assertIn("quote-not-found", rows[0][4])

if __name__ == "__main__":
    unittest.main()
