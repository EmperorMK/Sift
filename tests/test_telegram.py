import json
import urllib.error
import os
import tempfile
import unittest
from unittest import mock

from sift import cache as cache_mod
from sift import telegram


def update_text(text="What is 421?", chat=42):
    return {"update_id": 1, "message": {"message_id": 7, "chat": {"id": chat}, "text": text}}


def update_document(mime="text/plain", name="notes.txt", caption=""):
    return {"update_id": 2, "message": {
        "message_id": 8, "chat": {"id": 42}, "caption": caption,
        "document": {"file_id": "file-1", "mime_type": mime, "file_name": name}}}


def update_photo():
    return {"update_id": 3, "message": {
        "message_id": 9, "chat": {"id": 42},
        "photo": [{"file_id": "small"}, {"file_id": "big"}]}}


class FakeResp:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.data


class FakeOpener:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, req, timeout=0):
        self.calls.append(req.full_url)
        return FakeResp(self.responses.pop(0))


ANSWER = json.dumps({"answers": [{
    "id": 1, "answer": "HTTP 421 is Misdirected Request.",
    "citations": [{"rfc": "RFC 9110", "section": "15.5.20",
                   "quote": "The 421 status code indicates that the request was directed at a server"}]}]})


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, "rfc9110.txt"), "w") as f:
            f.write("15.5.20.  Misdirected Request\n\n   The 421 status code indicates that the request was directed at a server that cannot produce a response.\n")

    def test_parse_text(self):
        m = telegram.parse_update(update_text())
        self.assertEqual((m["chat_id"], m["type"], m["text"]), (42, "text", "What is 421?"))

    def test_parse_document(self):
        m = telegram.parse_update(update_document())
        self.assertEqual((m["type"], m["file_id"], m["mime"], m["filename"]),
                         ("document", "file-1", "text/plain", "notes.txt"))

    def test_parse_photo_takes_largest(self):
        self.assertEqual(telegram.parse_update(update_photo())["file_id"], "big")

    def test_parse_ignores_unknown(self):
        self.assertIsNone(telegram.parse_update({"message": {"chat": {"id": 1}, "sticker": {}}}))
        self.assertIsNone(telegram.parse_update({}))

    def test_identity_is_canned(self):
        from sift import pipeline
        self.assertTrue(pipeline.is_identity_question("who made you?"))
        self.assertTrue(pipeline.is_identity_question("what's your name"))
        self.assertFalse(pipeline.is_identity_question("what does RFC 9110 say about 421?"))
        msg = telegram.parse_update(update_text("who made you?"))
        self.assertEqual(telegram.reply_for(msg, {"subq_key": "k", "tg_token": "t"}, self.dir),
                         pipeline.IDENTITY)

    def test_normalize_command(self):
        self.assertEqual(telegram.normalize_command("/Start@usesiftbot now"), "/start")
        self.assertEqual(telegram.normalize_command("  /help "), "/help")
        self.assertEqual(telegram.normalize_command(""), "")

    def test_start_and_help_return_intro(self):
        for text in ("/start", "/start@usesiftbot", "/help"):
            msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9}, "text": text}})
            self.assertEqual(telegram.reply_for(msg, {"subq_key": "k", "tg_token": "t"}, self.dir),
                             telegram.INTRO)

    def test_download_file_falls_back_to_mtproto(self):
        big = {"ok": True, "result": {"file_path": "docs/x.pdf"}}
        calls = []

        class Resp:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self.body

        def opener(req, timeout=0):
            calls.append(req.full_url)
            if len(calls) == 1:
                return Resp(json.dumps(big).encode())
            raise urllib.error.HTTPError("u", 413, "too big", {}, None)
        with mock.patch("sift.mtproto.available", return_value=True), \
                mock.patch("sift.mtproto.download_media", return_value=b"BIG") as dm:
            data = telegram.download_file("tok", "f1", opener=opener, chat_id=9, message_id=3)
        self.assertEqual(data, b"BIG")
        dm.assert_called_once_with("tok", 9, 3)

    def test_download_file_uses_cache(self):
        opener = FakeOpener([json.dumps({"result": {"file_path": "docs/notes.txt"}}).encode(), b"file-bytes"])
        cache = cache_mod.FileCache(tempfile.mkdtemp())
        self.assertEqual(telegram.download_file("tok", "file-1", cache=cache, opener=opener), b"file-bytes")
        self.assertEqual(telegram.download_file("tok", "file-1", cache=cache, opener=opener), b"file-bytes")
        self.assertEqual(len(opener.calls), 2)  # the second call was a cache hit

    def test_handle_text_verifies(self):
        data = {"choices": [{"message": {"content": ANSWER}}]}
        with mock.patch("sift.ask.ask", return_value=data):
            reply = telegram.handle_message(telegram.parse_update(update_text()), {"subq_key": "k"}, self.dir)
        self.assertIn("Misdirected", reply)
        self.assertIn("[1/1 citations verified]", reply)

    def test_handle_document(self):
        data = {"choices": [{"message": {"content": ANSWER}}]}
        with mock.patch("sift.ask.ask", return_value=data) as ask:
            reply = telegram.handle_message(
                telegram.parse_update(update_document()),
                {"subq_key": "k", "tg_token": "t"}, self.dir,
                downloader=lambda fid, token, cache=None: b"hello doc")
        self.assertIn("Misdirected", reply)
        self.assertIn('name="notes.txt"', ask.call_args[0][0])
        self.assertIn("hello doc", ask.call_args[0][0])

    def test_handle_unreadable_document(self):
        reply = telegram.handle_message(
            telegram.parse_update(update_document(mime="application/octet-stream", name="a.bin")),
            {"subq_key": "k", "tg_token": "t"}, self.dir,
            downloader=lambda fid, token, cache=None: b"PK")
        self.assertIn("PDFs, DOCX", reply)


    def test_send_document_multipart(self):
        captured = {}

        class Resp(FakeResp):
            def read(self):
                return b'{"ok": true}'

        def opener(req, timeout=0):
            captured["ct"] = req.get_header("Content-type")
            captured["body"] = req.data
            return Resp(b"")

        telegram.send_document("tok", 42, "a.md", b"hello", opener=opener)
        self.assertIn("multipart/form-data", captured["ct"])
        self.assertIn(b'name="chat_id"', captured["body"])
        self.assertIn(b'filename="a.md"', captured["body"])
        self.assertIn(b"hello", captured["body"])

    def test_extract_and_redact_commands(self):
        parsed = {"fields": {"vendor": {"value": "Acme"}}}
        with mock.patch("sift.extract.extract", return_value=(parsed, {"prompt_tokens": 5})):
            reply = telegram.reply_for(telegram.parse_update(update_text("/extract vendor")),
                                       {"subq_key": "k", "tg_token": "t"}, self.dir)
        self.assertIn("vendor: Acme", reply)
        reply = telegram.reply_for(telegram.parse_update(update_text("/redact mail a@b.co")),
                                   {"subq_key": "k", "tg_token": "t"}, self.dir)
        self.assertIn("[REDACTED:email]", reply)

    def test_media_method_by_extension(self):
        self.assertEqual(telegram.media_method("a.png"), "sendPhoto")
        self.assertEqual(telegram.media_method("a.mp4"), "sendVideo")
        self.assertEqual(telegram.media_method("a.mp3"), "sendAudio")
        self.assertEqual(telegram.media_method("a.gif"), "sendAnimation")
        self.assertEqual(telegram.media_method("a.md"), "sendDocument")

    def test_send_media_uses_photo_field_for_png(self):
        captured = {}

        class Resp(FakeResp):
            def read(self):
                return b'{"ok": true}'

        def opener(req, timeout=0):
            captured["url"] = req.full_url
            captured["body"] = req.data
            return Resp(b"")

        telegram.send_media("tok", 42, "chart.png", b"PNGDATA", caption="x" * 2000, opener=opener)
        self.assertTrue(captured["url"].endswith("/sendPhoto"))
        self.assertIn(b'name="photo"', captured["body"])
        self.assertIn(b"PNGDATA", captured["body"])
        self.assertNotIn(b"x" * 1001, captured["body"])  # caption truncated

    def test_failed_download_is_a_reply_not_a_crash(self):
        msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9},
                                                 "document": {"file_id": "f", "mime_type": "application/pdf"}}})
        def boom(file_id, token, cache=None):
            raise RuntimeError("too big")
        reply = telegram.handle_message(msg, {"tg_token": "t", "subq_key": "k"}, self.dir, downloader=boom)
        self.assertIn("could not download", reply)

    def test_audio_gets_a_friendly_reply(self):
        msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9},
                                                 "voice": {"file_id": "v"}}})
        self.assertEqual(msg["type"], "unsupported")
        reply = telegram.handle_message(msg, {"tg_token": "t", "subq_key": "k"}, self.dir)
        self.assertIn("can't read video", reply)

    def test_video_is_sent_as_frames(self):
        msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9},
                                                 "video": {"file_id": "v"}, "caption": "what happens?"}})
        self.assertEqual(msg["type"], "video")
        data = {"choices": [{"message": {"content": '{"answers": [{"id": 1, "answer": "a cat"}]}'}}]}
        with mock.patch("sift.video.frames", return_value=[b"J1", b"J2"]), \
                mock.patch("sift.ask.ask", return_value=data) as ask:
            reply = telegram.handle_message(
                msg, {"tg_token": "t", "subq_key": "k"}, self.dir,
                downloader=lambda file_id, token, cache=None: b"VIDEO")
        self.assertIn("a cat", reply)
        self.assertEqual(len(ask.call_args.kwargs["image_uri"]), 2)

    def test_history_is_kept_and_reused(self):
        state = {}
        data = {"choices": [{"message": {"content": "yes"}}]}
        with mock.patch("sift.pipeline.is_document_question", return_value=False), \
                mock.patch("sift.ask.ask", return_value=data) as ask:
            telegram.reply_for(telegram.parse_update(update_text("my name is Ann")),
                               {"subq_key": "k", "tg_token": "t"}, self.dir, state=state)
            telegram.reply_for(telegram.parse_update(update_text("what is my name?")),
                               {"subq_key": "k", "tg_token": "t"}, self.dir, state=state)
        self.assertIn("Ann", ask.call_args[0][0])
        self.assertEqual(len(state["history"]), 4)

    def test_history_budget_follows_reported_usage(self):
        state = {"history": [{"role": "user", "content": "old " * 1000},
                             {"role": "assistant", "content": "newest"}],
                 "usage": {"prompt_tokens": 3_999_000}}
        block = telegram._history_text(state)
        self.assertIn("newest", block)
        self.assertNotIn("old old", block)  # no room left per the provider's count
        state["usage"] = {"prompt_tokens": 1000}
        self.assertIn("old old", telegram._history_text(state))

    def test_compaction_at_90_percent(self):
        state = {"history": [{"role": "user", "content": f"m{i}"} for i in range(10)],
                 "usage": {"prompt_tokens": 3_600_000}}
        data = {"choices": [{"message": {"content": "SUMMARY"}}]}
        with mock.patch("sift.ask.ask", return_value=data):
            telegram._compact(state, {"subq_key": "k"})
        self.assertEqual(state["summary"], "SUMMARY")
        self.assertEqual(len(state["history"]), 4)
        self.assertIn("SUMMARY", telegram._history_text(state))

    def test_zip_document_is_unpacked(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.txt", "alpha text")
            z.writestr("b.md", "beta text")
            z.writestr("c.bin", b"\x00\x01")
        msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9},
                                                 "document": {"file_id": "z", "file_name": "pack.zip",
                                                              "mime_type": "application/zip"}}})
        data = {"choices": [{"message": {"content": '{"answers": [{"id": 1, "answer": "ok"}]}'}}]}
        with mock.patch("sift.ask.ask", return_value=data) as ask:
            telegram.handle_message(msg, {"tg_token": "t", "subq_key": "k"}, self.dir,
                                    downloader=lambda f, t, cache=None: buf.getvalue())
        prompt = ask.call_args[0][0]
        self.assertIn("alpha text", prompt)
        self.assertIn("beta text", prompt)
        self.assertNotIn("c.bin", prompt)

    def test_zip_with_edit_caption_runs_the_suite(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("msa.txt", "Payment terms are Net-30.")
        msg = telegram.parse_update({"message": {"message_id": 1, "chat": {"id": 9}, "caption": "/edit Net-30 to Net-60",
                                                 "document": {"file_id": "z", "file_name": "suite.zip",
                                                              "mime_type": "application/zip"}}})
        with mock.patch("sift.edit.plan_suite", return_value=[{"file": "msa.txt", "find": "Net-30", "replace": "Net-60"}]), \
                mock.patch("sift.telegram.send_document") as send:
            reply = telegram.handle_message(msg, {"tg_token": "t", "subq_key": "k"}, self.dir,
                                            downloader=lambda f, t, cache=None: buf.getvalue())
        self.assertIn("only docx/xlsx", reply)
        send.assert_not_called()

    def test_recap_echo_is_stripped(self):
        history = "Earlier in this chat (background only - never repeat or quote it):\nuser: Hey\nassistant: Hi there\n\n"
        reply = ("Q: Earlier in this chat:\nuser: Hey\nassistant: Hi there\n\n"
                 "Q: Earlier in this chat:\nuser: Hey\nassistant: Hi there\n\nThe answer is 42.")
        self.assertEqual(telegram._strip_recap(reply, history), "The answer is 42.")
        self.assertEqual(telegram._strip_recap("Just an answer.", history), "Just an answer.")
        self.assertEqual(telegram._strip_recap("no history here", ""), "no history here")

    def test_history_is_labelled_as_background(self):
        state = {"history": [{"role": "user", "content": "Hey"},
                             {"role": "assistant", "content": "Hi there"}]}
        text = telegram._history_text(state)
        self.assertIn("background only", text)
        self.assertIn("user: Hey", text)

    def test_fetch_command(self):
        with mock.patch("sift.corpus.fetch_many") as fm:
            reply = telegram.reply_for(telegram.parse_update(update_text("/fetch 9110 8446")),
                                       {"subq_key": "k", "tg_token": "t"}, self.dir)
        fm.assert_called_once_with(self.dir, [9110, 8446])
        self.assertIn("corpus now has 1 documents", reply)

    def test_verify_and_report_commands(self):
        state = {"parsed": json.loads(ANSWER),
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 50,
                           "completion_tokens_details": {"reasoning_tokens": 30}},
                 "verified": 1, "total": 1}
        reply = telegram.reply_for(telegram.parse_update(update_text("/verify")),
                                   {"subq_key": "k", "tg_token": "t"}, self.dir, state=state)
        self.assertIn("1/1 citations verified", reply)
        reply = telegram.reply_for(telegram.parse_update(update_text("/report")),
                                   {"subq_key": "k", "tg_token": "t"}, self.dir, state=state)
        self.assertIn("1,000 prompt", reply)
        self.assertIn("1/1 citations verified", reply)

    def test_ask_forces_document_path(self):
        data = {"choices": [{"message": {"content": ANSWER}}]}
        with mock.patch("sift.pipeline.is_document_question", return_value=False), \
                mock.patch("sift.ask.ask", return_value=data) as ask:
            reply = telegram.reply_for(telegram.parse_update(update_text("/ask What is 421?")),
                                       {"subq_key": "k", "tg_token": "t"}, self.dir)
        self.assertIn("Misdirected", reply)
        self.assertTrue(ask.called)


if __name__ == "__main__":
    unittest.main()
