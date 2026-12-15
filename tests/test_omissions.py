import unittest
from unittest import mock

from sift import omissions

DOCS = [
    ("msa.txt", "Master Services Agreement. See Exhibit C (Data Processing Addendum) on page 14.\n"
                "Page 1 of 4\nPage 2 of 4\nPage 4 of 4\nSignature: Acme Corp, a subsidiary of Globex."),
    ("pricing.txt", "Pricing schedule. Exhibit C rates apply."),
]

ANSWER = {"findings": [
    {"kind": "missing-exhibit", "expected": "Exhibit C", "why": "referenced but absent",
     "quote": "See Exhibit C (Data Processing Addendum)", "source": "msa.txt", "severity": "high"},
    {"kind": "unsigned", "expected": "Globex signature", "why": "subsidiary signs, preamble names only Acme",
     "quote": "this sentence does not exist", "source": "msa.txt", "severity": "medium"},
]}


class OmissionsTest(unittest.TestCase):
    def test_page_gaps_are_found_mechanically(self):
        gaps = omissions.scan_structure(DOCS)
        pages = [g for g in gaps if g["kind"] == "pages"]
        self.assertEqual(len(pages), 1)
        self.assertIn("3", pages[0]["detail"])

    def test_referenced_but_absent_exhibit_is_found_mechanically(self):
        gaps = omissions.scan_structure(DOCS)
        exhibits = [g for g in gaps if g["kind"] == "exhibit"]
        self.assertEqual([g["exhibit"] for g in exhibits], ["C"])

    def test_present_exhibit_is_not_flagged(self):
        docs = DOCS + [("exhibit-c-dpa.txt", "The data processing addendum.")]
        gaps = omissions.scan_structure(docs)
        self.assertFalse([g for g in gaps if g["kind"] == "exhibit"])

    def test_findings_are_quote_checked(self):
        findings = omissions.check([dict(f) for f in ANSWER["findings"]], DOCS)
        self.assertTrue(findings[0]["verified"])
        self.assertFalse(findings[1]["verified"])
        self.assertTrue(findings[0]["still_missing"])

    def test_audit_merges_both_layers(self):
        import json
        data = {"choices": [{"message": {"content": json.dumps(ANSWER)}}],
                "usage": {"prompt_tokens": 5}}
        with mock.patch("sift.ask.ask", return_value=data):
            gaps, findings, usage = omissions.audit(DOCS, "k")
        self.assertTrue(gaps)
        self.assertEqual(usage["prompt_tokens"], 5)
        self.assertEqual(len(findings), 2)
        out = omissions.render(gaps, findings)
        self.assertIn("✗ quote not found", out)


if __name__ == "__main__":
    unittest.main()
