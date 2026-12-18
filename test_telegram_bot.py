"""Checks the requests telegram_bot.py sends to Telegram.

Run: python -m unittest discover -s <this folder> -p "test_*.py"
dynamic_credentials exists only on the Muse VM, so a fake hands out a surrogate.
"""
import io
import json
import os
import sys
import tempfile
import types
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SURROGATE = "hsurr:abc:def"
fake = types.ModuleType("dynamic_credentials")
fake.dynamic_credential_entry = lambda name: {"name": "access_token", "surrogate": SURROGATE,
                                              "placement": {"url_path_segment": "/bot{}"}} \
    if name == "custom.telegram-bot" else None
fake.ensure_allowed_url = lambda url, hosts: None
fake.read_json_response = lambda response: json.loads(response.read() or b"{}")
sys.modules["dynamic_credentials"] = fake
sys.path.insert(0, str(Path(__file__).parent / "custom.telegram-bot" / "bin"))
import telegram_bot  # noqa: E402

API = "https://api.telegram.org/bot" + SURROGATE + "/"
OK = b'{"ok":true,"result":{"message_id":7}}'


class Response(io.BytesIO):
    status = 200
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    """Answers each request in turn with the next body, or raises it when it is an exception."""

    def __init__(self, *answers):
        self.requests, self.answers = [], list(answers) or [OK]

    def open(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)


def run(args, opener, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(telegram_bot.urllib.request, "build_opener", return_value=opener), \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
        code = telegram_bot.main(["telegram_bot.py"] + args)
    return code, out.getvalue()


def body(request):
    return json.loads(request.data)


class TelegramBotTest(unittest.TestCase):
    def ok(self, args, stdin="", *answers):
        opener = Opener(*answers)
        code, out = run(args, opener, stdin)
        self.assertEqual(code, 0, out)
        return opener.requests, json.loads(out)

    def test_raw_surrogate_in_the_path(self):
        (request,), _ = self.ok(["info"])
        self.assertEqual((request.full_url, request.get_method()), (API + "getMe", "POST"))
        self.assertNotIn("%3A", request.full_url)

    def test_send_replies_to_the_message(self):
        (request,), out = self.ok(["send", "-100123", "42"], "こんにちは\n2 行目\n")
        self.assertEqual(request.full_url, API + "sendMessage")
        self.assertEqual(body(request), {"chat_id": "-100123", "text": "こんにちは\n2 行目",
                                         "reply_parameters": {"message_id": 42, "allow_sending_without_reply": True}})
        self.assertEqual((out["sent"], out["chunks"]), (1, 1))

    def test_long_text_is_split_and_only_the_first_piece_replies(self):
        requests, out = self.ok(["send", "5", "9"], "a" * 8005)
        self.assertEqual([len(body(r)["text"]) for r in requests], [4000, 4000, 5])
        self.assertEqual(["reply_parameters" in body(r) for r in requests], [True, False, False])
        self.assertEqual((out["sent"], out["chunks"]), (3, 3))

    def test_send_stops_at_the_first_failure(self):
        error = urllib.error.HTTPError(API, 429, "Too Many Requests", {},
                                       io.BytesIO(b'{"ok":false,"error_code":429,"description":"retry"}'))
        opener = Opener(OK, error, OK)
        code, out = run(["send", "5"], opener, "b" * 8001)
        self.assertEqual(code, 1)
        self.assertEqual((json.loads(out)["sent"], json.loads(out)["chunks"], len(opener.requests)), (1, 3, 2))

    def test_photo_upload_from_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pic.png")
            Path(path).write_bytes(b"\x89PNG data")
            (request,), _ = self.ok(["photo", "5", path, "42"])
        self.assertEqual(request.full_url, API + "sendPhoto")
        self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="photo"; filename="pic.png"\r\nContent-Type: image/png\r\n\r\n\x89PNG data\r\n', request.data)
        self.assertIn(b'name="chat_id"\r\n\r\n5\r\n', request.data)
        self.assertIn(b'{"message_id": 42, "allow_sending_without_reply": true}', request.data)

    def test_photo_url_document_and_sticker_by_reference(self):
        for args, method, field in ((["photo", "5", "https://example.com/a.jpg"], "sendPhoto", "photo"),
                                    (["document", "5", "BQACAgIAAx0"], "sendDocument", "document"),
                                    (["sticker", "5", "CAACAgIAAxk"], "sendSticker", "sticker")):
            (request,), _ = self.ok(args)
            self.assertEqual(request.full_url, API + method)
            self.assertEqual(body(request), {"chat_id": "5", field: args[2]})

    def test_typing_react_and_profile(self):
        cases = ((["typing", "5"], "sendChatAction", {"chat_id": "5", "action": "typing"}),
                 (["react", "5", "7"], "setMessageReaction",
                  {"chat_id": "5", "message_id": 7, "reaction": [{"type": "emoji", "emoji": "👀"}]}),
                 (["react", "5", "7", "👍"], "setMessageReaction",
                  {"chat_id": "5", "message_id": 7, "reaction": [{"type": "emoji", "emoji": "👍"}]}),
                 (["profile", "5"], "getChat", {"chat_id": "5"}))
        for args, method, expected in cases:
            (request,), _ = self.ok(args)
            self.assertEqual((request.full_url, body(request)), (API + method, expected))

    def test_file_is_found_then_downloaded(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "got.jpg")
            requests, out = self.ok(["file", "AgAD", path], "",
                                    b'{"ok":true,"result":{"file_id":"AgAD","file_path":"photos/file_1.jpg"}}',
                                    b"\xff\xd8 jpeg")
            self.assertEqual(Path(path).read_bytes(), b"\xff\xd8 jpeg")
        self.assertEqual(body(requests[0]), {"file_id": "AgAD"})
        self.assertEqual((requests[1].full_url, requests[1].get_method()),
                         ("https://api.telegram.org/file/bot" + SURROGATE + "/photos/file_1.jpg", "GET"))
        self.assertEqual(out["response"], {"ok": True, "result": {"saved_to": path, "bytes": 7}})

    def test_webhook_secret_comes_from_the_file_and_is_not_printed(self):
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "tg.secret")
            Path(secret).write_text("s3cret-value\n", encoding="utf-8")
            (request,), out = self.ok(["webhook-set", "https://relay.example/in/tg", secret], "",
                                      b'{"ok":true,"result":true,"description":"Webhook was set"}')
        self.assertEqual(body(request), {"url": "https://relay.example/in/tg", "secret_token": "s3cret-value",
                                         "allowed_updates": ["message", "edited_message"]})
        self.assertNotIn("s3cret", json.dumps(out))

    def test_bad_input_sends_nothing(self):
        cases = ((["send", "5"], ""), (["send", "5", "abc"], "hi"), (["photo", "5", "x.png", "x"], ""),
                 (["react", "5", "x"], ""), (["webhook-set", "https://a.example", "/no/such/file"], ""),
                 (["getUpdates"], ""), (["deleteWebhook"], ""), (["info", "extra"], ""), ([], ""))
        for args, stdin in cases:
            opener = Opener()
            self.assertEqual(run(args, opener, stdin)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_network_failure_reports_null_status(self):
        code, out = run(["typing", "5"], Opener(urllib.error.URLError("timed out")))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"status": None, "response": {"error": "URLError: <urlopen error timed out>"}})


if __name__ == "__main__":
    unittest.main()
