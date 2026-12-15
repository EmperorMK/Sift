import os
import unittest
from unittest import mock

from sift import mtproto


class MTProtoTest(unittest.TestCase):
    def test_available_requires_both_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SIFT_API_ID", None)
            os.environ.pop("SIFT_API_HASH", None)
            self.assertFalse(mtproto.available())
            os.environ["SIFT_API_ID"] = "123"
            self.assertFalse(mtproto.available())
            os.environ["SIFT_API_HASH"] = "abc"
            self.assertTrue(mtproto.available())

    def test_send_media_without_credentials_raises(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SIFT_API_ID", None)
            os.environ.pop("SIFT_API_HASH", None)
            with self.assertRaises(RuntimeError):
                mtproto.send_media("tok", 1, "big.pdf", b"x")

    def test_bot_api_cap_is_50mb(self):
        self.assertEqual(mtproto.BOT_API_CAP, 50 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
