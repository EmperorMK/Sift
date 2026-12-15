import tempfile
import unittest

from sift import cache as cache_mod


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.cache = cache_mod.FileCache(tempfile.mkdtemp())

    def test_miss_then_hit_text(self):
        self.assertIsNone(self.cache.get("k"))
        self.cache.set("k", "value")
        self.assertEqual(self.cache.get("k"), "value")

    def test_bytes_roundtrip(self):
        self.cache.set("b", b"\x00\xffbinary")
        self.assertEqual(self.cache.get("b"), b"\x00\xffbinary")

    def test_expiry(self):
        self.cache.set("k", "value", ttl=-1)  # already expired
        self.assertIsNone(self.cache.get("k"))

    def test_ttl_zero_means_no_expiry(self):
        self.cache.set("k", "value", ttl=0)
        self.assertEqual(self.cache.get("k"), "value")

    def test_keys_are_isolated(self):
        self.cache.set("a", "1")
        self.cache.set("b", "2")
        self.assertEqual((self.cache.get("a"), self.cache.get("b")), ("1", "2"))

    def test_null_cache(self):
        nc = cache_mod.NullCache()
        nc.set("k", "v")
        self.assertIsNone(nc.get("k"))

    def test_make_cache_disabled(self):
        self.assertIsInstance(cache_mod.make_cache(enabled=False), cache_mod.NullCache)
        self.assertIsInstance(cache_mod.make_cache(root=tempfile.mkdtemp()), cache_mod.FileCache)


if __name__ == "__main__":
    unittest.main()
