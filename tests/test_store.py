import os
import tempfile
import unittest

from sift.store import Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "sift.db")
        self.store = Store(self.path)

    def test_roundtrip(self):
        self.assertEqual(self.store.get(1), {})
        self.store.set(1, {"verified": 3, "total": 4, "question": "q?"})
        self.assertEqual(self.store.get(1), {"verified": 3, "total": 4, "question": "q?"})

    def test_chats_are_isolated(self):
        self.store.set(1, {"question": "one"})
        self.store.set(2, {"question": "two"})
        self.assertEqual(self.store.get(1)["question"], "one")
        self.assertEqual(self.store.get(2)["question"], "two")
        self.assertEqual(self.store.get(3), {})

    def test_survives_reconnect(self):
        self.store.set(7, {"parsed": {"answers": [{"id": 1, "answer": "a"}]}})
        self.store.close()
        again = Store(self.path)
        self.assertEqual(again.get(7)["parsed"]["answers"][0]["answer"], "a")

    def test_update_overwrites(self):
        self.store.set(1, {"a": 1})
        self.store.set(1, {"b": 2})
        self.assertEqual(self.store.get(1), {"b": 2})


if __name__ == "__main__":
    unittest.main()
