import contextlib
import io
import unittest

from sift import cli


class CliTest(unittest.TestCase):
    def test_completion_outputs(self):
        for shell in ("bash", "zsh", "fish"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["completion", shell])
            self.assertEqual(code, 0)
            self.assertIn("sift", buf.getvalue())

    def test_missing_answer_is_a_config_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["verify", "--answer", "definitely-not-here.json"]), 2)

    def test_missing_corpus_hint(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cli.main(["verify", "--dir", "no-such-dir", "--answer", "answer.json"])
        self.assertEqual(code, 2)
        self.assertIn("sift fetch", err.getvalue())


if __name__ == "__main__":
    unittest.main()
