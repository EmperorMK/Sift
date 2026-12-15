import json
import unittest
from unittest import mock

from sift import state


DOCS = [
    ("msa-2023.txt", "Master Services Agreement 2023. The SLA penalty cap is USD 100,000."),
    ("amendment-2024.txt", "Amendment 1, 2024. Notwithstanding Section 4.2, the SLA penalty cap is raised to USD 250,000."),
    ("waiver-email-2025.txt", "Email 2025: temporary waiver, the SLA penalty cap is waived until 2025-12-31."),
    ("side-letter-unsigned.txt", "Unsigned side letter: the SLA penalty cap should be USD 50,000."),
]

ANSWER = {
    "fields": {
        "SLA penalty cap": {
            "effective": "USD 250,000",
            "claims": [
                {"value": "USD 100,000", "source": "msa-2023.txt", "date": "2023-01-01",
                 "authority": "contract", "status": "superseded",
                 "quote": "The SLA penalty cap is USD 100,000."},
                {"value": "USD 250,000", "source": "amendment-2024.txt", "date": "2024-05-01",
                 "authority": "amendment", "status": "active",
                 "quote": "the SLA penalty cap is raised to USD 250,000"},
                {"value": "waived", "source": "waiver-email-2025.txt", "date": "2025-03-01",
                 "authority": "email", "status": "expired",
                 "quote": "this is not in any document"},
            ],
            "chain": ["2023 MSA set the cap at 100k", "2024 amendment raised it to 250k",
                      "2025 waiver expired"],
        }
    }
}


class StateTest(unittest.TestCase):
    def test_prompt_has_documents_fields_and_as_of(self):
        prompt = state.build_prompt(DOCS, ["SLA penalty cap"], as_of="2026-01-01")
        self.assertIn("FILE: amendment-2024.txt", prompt)
        self.assertIn("SLA penalty cap", prompt)
        self.assertIn("2026-01-01", prompt)
        self.assertIn("notwithstanding", prompt)

    def test_check_verifies_quotes_mechanically(self):
        parsed = state.check(json.loads(json.dumps(ANSWER)), DOCS)
        claims = parsed["fields"]["SLA penalty cap"]["claims"]
        self.assertTrue(claims[0]["verified"])
        self.assertTrue(claims[1]["verified"])
        self.assertFalse(claims[2]["verified"])  # quote is not in the named document

    def test_numbers_quotes_and_dashes_are_normalized(self):
        docs = [("a.txt", "The fee is $13,373,000 and the cap is \u201c250,000\u201d \u2014 final.")]
        parsed = {"fields": {"fee": {"claims": [
            {"source": "a.txt", "quote": "The fee is $13,373,000.00"},
            {"source": "a.txt", "quote": "the cap is \"250,000\" - final"},
            {"source": "a.txt", "quote": "the cap is 999"}]}}}
        claims = state.check(parsed, docs)["fields"]["fee"]["claims"]
        self.assertTrue(claims[0]["verified"])
        self.assertTrue(claims[1]["verified"])
        self.assertFalse(claims[2]["verified"])

    def test_render_shows_effective_value_chain_and_marks(self):
        parsed = state.check(json.loads(json.dumps(ANSWER)), DOCS)
        out = state.render(parsed)
        self.assertIn("SLA penalty cap: USD 250,000", out)
        self.assertIn("2/3 quotes verified", out)
        self.assertIn("2024 amendment raised it to 250k", out)
        self.assertIn("✗", out)

    def test_compile_state_parses_wrapped_json(self):
        data = {"choices": [{"message": {"content": "```json\n" + json.dumps(ANSWER) + "\n```"}}],
                "usage": {"prompt_tokens": 9}}
        with mock.patch("sift.ask.ask", return_value=data):
            parsed, usage = state.compile_state(DOCS, ["SLA penalty cap"], "k")
        self.assertEqual(usage["prompt_tokens"], 9)
        self.assertFalse(parsed["fields"]["SLA penalty cap"]["claims"][2]["verified"])


if __name__ == "__main__":
    unittest.main()
