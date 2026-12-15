import unittest
from unittest import mock

from sift import invariants


VALUES = {"subtotal": 100.0, "tax": 7.5, "total": 107.5, "ship_date": "2025-01-10",
          "delivery_date": "2025-01-15"}


class RunExprTest(unittest.TestCase):
    def test_arithmetic(self):
        self.assertTrue(invariants.run_expr("abs(subtotal + tax - total) < 0.01", VALUES))
        self.assertFalse(invariants.run_expr("abs(subtotal - total) < 0.01", VALUES))

    def test_dates(self):
        self.assertTrue(invariants.run_expr('date(ship_date) <= date(delivery_date)', VALUES))

    def test_statements_and_imports_are_refused(self):
        with self.assertRaises(Exception):
            invariants.run_expr("x = 1", VALUES)
        with self.assertRaises(Exception):
            invariants.run_expr("__import__('os').getcwd()", VALUES)


def answer(obj):
    import json
    return {"choices": [{"message": {"content": json.dumps(obj)}}]}


class ProveTest(unittest.TestCase):
    def test_passing_invariant_is_proved_without_repair(self):
        with mock.patch("sift.invariants.propose",
                        return_value=[{"name": "reconciles", "expr": "abs(subtotal + tax - total) < 0.01"}]), \
                mock.patch("sift.invariants.repair") as repair:
            out = invariants.prove(VALUES, ["doc"], "k")
        repair.assert_not_called()
        self.assertTrue(out[0]["proved"])
        self.assertEqual(out[0]["history"][-1]["expr"], "abs(subtotal + tax - total) < 0.01")

    def test_failed_invariant_is_repaired(self):
        with mock.patch("sift.invariants.propose",
                        return_value=[{"name": "dates", "expr": "date(ship_date) > date(delivery_date)"}]), \
                mock.patch("sift.invariants.repair",
                           return_value={"expr": "date(ship_date) <= date(delivery_date)", "data_wrong": False}):
            out = invariants.prove(VALUES, ["doc"], "k")
        self.assertTrue(out[0]["proved"])
        self.assertEqual(len(out[0]["history"]), 2)
        self.assertFalse(out[0]["history"][0]["ok"])

    def test_repair_can_declare_the_data_wrong(self):
        with mock.patch("sift.invariants.propose", return_value=[{"name": "total", "expr": "total == 0"}]), \
                mock.patch("sift.invariants.repair",
                           return_value={"data_wrong": True, "note": "total does not match the line items"}):
            out = invariants.prove(VALUES, ["doc"], "k")
        self.assertFalse(out[0]["proved"])
        self.assertTrue(out[0]["data_wrong"])
        self.assertIn("does not match", invariants.render(out))


if __name__ == "__main__":
    unittest.main()
