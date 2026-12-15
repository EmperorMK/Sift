import json
import os
import tempfile
import unittest
from unittest import mock

from sift import extract


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "rfc9110.txt"), "w") as f:
            f.write("HTTP semantics text")

    def test_prompt_contains_fields_corpus_and_extra_documents(self):
        prompt = extract.build_prompt(self.dir, ["vendor", "total"],
                                      extra_documents=[("memo.txt", "the memo body")])
        self.assertIn("vendor, total", prompt)
        self.assertIn("FILE: rfc9110.txt", prompt)
        self.assertIn("HTTP semantics text", prompt)
        self.assertIn('name="memo.txt"', prompt)
        self.assertIn("the memo body", prompt)

    def test_to_csv(self):
        parsed = {"fields": {"vendor": {"value": "Acme"}, "total": {"value": "10"}}}
        self.assertEqual(extract.to_csv(parsed, ["vendor", "total"]).splitlines(),
                         ["vendor,total", "Acme,10"])

    def test_extract_parses_wrapped_json(self):
        data = {"choices": [{"message": {"content": '```json\n{"fields": {"a": {"value": "1"}}}\n```'}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}
        with mock.patch("sift.ask.ask", return_value=data):
            parsed, usage = extract.extract(self.dir, ["a"], "k")
        self.assertEqual(parsed["fields"]["a"]["value"], "1")
        self.assertEqual(usage["prompt_tokens"], 5)

    def test_extract_rejects_non_json(self):
        data = {"choices": [{"message": {"content": "sorry, no idea"}}]}
        with mock.patch("sift.ask.ask", return_value=data):
            with self.assertRaises(ValueError):
                extract.extract(self.dir, ["a"], "k")


if __name__ == "__main__":
    unittest.main()
