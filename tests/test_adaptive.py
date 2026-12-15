import os
import tempfile
import unittest

from sift import adaptive

CORPUS = """RFC 9110 test document.

15.5.20.  Misdirected Request

   The 421 status code indicates that the request was directed at a server
   that cannot produce a response.

15.5.21.  Another Section

   Something else entirely.
"""


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "rfc9110.txt"), "w") as f:
            f.write(CORPUS)

    def test_exact_section_routes_to_lookup(self):
        r = adaptive.route("What does RFC 9110 section 15.5.20 say?", self.dir)
        self.assertEqual(r["path"], "lookup")
        self.assertIn("421 status code", r["hit"]["text"])

    def test_ambiguous_or_missing_section_escalates(self):
        r = adaptive.route("What does RFC 9110 section 99.1 say?", self.dir)
        self.assertEqual(r["path"], "full")

    def test_identity_is_canned(self):
        self.assertEqual(adaptive.route("who made you?", self.dir)["path"], "canned")

    def test_open_question_is_full(self):
        self.assertEqual(adaptive.route("Compare caching between RFC 9110 and 9111", self.dir)["path"], "full")

    def test_duplicate_sections_are_not_served(self):
        with open(os.path.join(self.dir, "copy.txt"), "w") as f:
            f.write(CORPUS)
        self.assertIsNone(adaptive.lookup(self.dir, "15.5.20"))

    def test_escalation_on_unverified(self):
        self.assertTrue(adaptive.needs_escalation(0.5))
        self.assertFalse(adaptive.needs_escalation(1.0))


class TelemetryTest(unittest.TestCase):
    def test_record_accumulates_per_route(self):
        state = {}
        adaptive.record(state, "lookup", {"prompt_tokens": 10}, 5)
        adaptive.record(state, "lookup", {"prompt_tokens": 20, "completion_tokens": 3}, 7)
        self.assertEqual(state["telemetry"]["lookup"]["count"], 2)
        self.assertEqual(state["telemetry"]["lookup"]["prompt_tokens"], 30)
        self.assertIn("lookup: 2x", adaptive.render_telemetry(state))


class GoldenTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "golden.jsonl")
        self.g = adaptive.Golden(self.path)
        self.g.add("What is the SLA cap?", "250,000")
        self.g.add("Who signed the MSA?", "Acme Corp")

    def test_override_becomes_a_case(self):
        self.assertEqual(len(self.g.cases()), 2)

    def test_run_reports_pass_fail_and_tokens(self):
        answers = {"What is the SLA cap?": ("The cap is USD 250,000.", {"prompt_tokens": 10}),
                   "Who signed the MSA?": ("Globex signed it.", {"prompt_tokens": 5})}
        report = self.g.run(lambda q: answers[q])
        self.assertEqual(report["passed"], 1)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["tokens"], 15)
        self.assertIn("✗", adaptive.render_golden(report))

    def test_gate_blocks_a_regression(self):
        base_answers = {"What is the SLA cap?": ("250,000", {}), "Who signed the MSA?": ("Acme Corp", {})}
        baseline = self.g.run(lambda q: base_answers[q])
        worse = {"What is the SLA cap?": ("I don't know", {}), "Who signed the MSA?": ("Acme Corp", {})}
        candidate = self.g.run(lambda q: worse[q])
        gate = self.g.gate(baseline, candidate)
        self.assertFalse(gate["ok"])
        self.assertEqual(gate["regressions"], ["What is the SLA cap?"])
        self.assertLess(gate["accuracy_after"], gate["accuracy_before"])

    def test_gate_passes_when_nothing_regressed(self):
        answers = {"What is the SLA cap?": ("250,000", {}), "Who signed the MSA?": ("Acme Corp", {})}
        baseline = self.g.run(lambda q: answers[q])
        gate = self.g.gate(baseline, self.g.run(lambda q: answers[q]))
        self.assertTrue(gate["ok"])


if __name__ == "__main__":
    unittest.main()
