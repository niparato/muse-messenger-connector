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
                                              "placement": {"url_path_segment": "/bot{}"}}
fake.ensure_allowed_url = lambda url, hosts: None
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
            mock.patch.object(telegram_bot.time, "sleep") as sleep, \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
        code = telegram_bot.main(["telegram_bot.py"] + args)
    run.slept = [c.args[0] for c in sleep.call_args_list]
    return code, out.getvalue()


def body(request):
    return json.loads(request.data)


def too_many(retry_after):
    data = json.dumps({"ok": False, "error_code": 429, "description": "Too Many Requests",
                       "parameters": {"retry_after": retry_after}}).encode()
    return urllib.error.HTTPError(API, 429, "Too Many Requests", {}, io.BytesIO(data))


def utf16(text):
    return len(text.encode("utf-16-le")) // 2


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

    def test_forum_topic_goes_on_every_call(self):
        requests, _ = self.ok(["send", "-100123/45", "42"], "x" * 4000 + "\n" + "y" * 200)
        self.assertEqual([body(r).get("message_thread_id") for r in requests], [45, 45])
        self.assertEqual(["reply_parameters" in body(r) for r in requests], [True, False])
        (request,), _ = self.ok(["typing", "-100123/45"])
        self.assertEqual(body(request), {"chat_id": "-100123", "message_thread_id": 45, "action": "typing"})
        (request,), _ = self.ok(["react", "-100123/45", "7"])
        self.assertEqual(body(request)["chat_id"], "-100123")
        self.assertNotIn("message_thread_id", body(request))

    def test_split_counts_utf16_and_cuts_after_a_newline(self):
        requests, _ = self.ok(["send", "5"], "あ" * 3000 + "\n" + "b" * 2000)
        self.assertEqual([body(r)["text"] for r in requests], ["あ" * 3000 + "\n", "b" * 2000])
        requests, out = self.ok(["send", "5"], "😀" * 3000)
        self.assertEqual([utf16(body(r)["text"]) for r in requests], [4096, 1904])
        self.assertEqual((out["sent"], out["chunks"]), (2, 2))

    def test_whitespace_is_not_sent_alone(self):
        requests, _ = self.ok(["send", "5"], "x" * 4096 + " \t ")
        self.assertEqual([body(r)["text"] for r in requests], ["x" * 4096])
        opener = Opener()
        self.assertEqual(run(["send", "5"], opener, " \n\t ")[0], 2)
        self.assertEqual(opener.requests, [])

    def test_a_short_429_is_waited_out(self):
        requests, out = self.ok(["send", "5"], "hi", too_many(3), OK)
        self.assertEqual((len(requests), run.slept, out["sent"]), (2, [3], 1))

    def test_a_failure_stops_and_hands_back_the_unsent_rest(self):
        text = "a" * 4000 + "\n" + "b" * 4000 + "\n" + "c" * 4000
        opener = Opener(OK, too_many(120), OK)
        code, out = run(["send", "5"], opener, text)
        out = json.loads(out)
        self.assertEqual((code, out["status"], out["sent"], out["chunks"]), (1, 429, 1, 3))
        self.assertEqual((out["unsent"], run.slept, len(opener.requests)), ("b" * 4000 + "\n" + "c" * 4000, [], 2))

    def test_photo_document_and_sticker_never_upload_a_local_path(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            local = f.name
        try:
            for args, method, field in ((["photo", "5", "https://example.com/a.jpg"], "sendPhoto", "photo"),
                                        (["document", "5", local], "sendDocument", "document"),
                                        (["sticker", "5", "CAACAgIAAxk", "9"], "sendSticker", "sticker")):
                (request,), _ = self.ok(args)
                self.assertEqual(request.get_header("Content-type"), "application/json")
                expected = {"chat_id": "5", field: args[2]}
                if len(args) == 4:
                    expected["reply_parameters"] = {"message_id": 9, "allow_sending_without_reply": True}
                self.assertEqual((request.full_url, body(request)), (API + method, expected))
        finally:
            os.remove(local)

    def test_upload_only_from_the_outbox(self):
        with tempfile.TemporaryDirectory() as outbox, tempfile.TemporaryDirectory() as elsewhere, \
                mock.patch.object(telegram_bot, "OUTBOX", outbox):
            Path(outbox, "pic.png").write_bytes(b"\x89PNG data")
            Path(outbox, "report.pdf").write_bytes(b"%PDF data")
            Path(elsewhere, "secret.txt").write_text("key", encoding="utf-8")
            (request,), _ = self.ok(["upload", "5/9", os.path.join(outbox, "pic.png"), "42"])
            self.assertEqual(request.full_url, API + "sendPhoto")
            self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
            self.assertIn(b'name="photo"; filename="pic.png"\r\nContent-Type: image/png\r\n\r\n\x89PNG data\r\n',
                          request.data)
            self.assertIn(b'name="message_thread_id"\r\n\r\n9\r\n', request.data)
            self.assertIn(b'{"message_id": 42, "allow_sending_without_reply": true}', request.data)
            (request,), _ = self.ok(["upload", "5", os.path.join(outbox, "report.pdf")])
            self.assertEqual(request.full_url, API + "sendDocument")
            for path in (os.path.join(elsewhere, "secret.txt"), os.path.join(outbox, "..", "x"),
                         os.path.join(outbox, "missing.png")):
                opener = Opener()
                self.assertEqual(run(["upload", "5", path], opener)[0], 2, path)
                self.assertEqual(opener.requests, [])

    def test_upload_falls_back_to_a_document_only_when_the_photo_is_refused(self):
        refused = urllib.error.HTTPError(API, 400, "Bad Request", {},
                                         io.BytesIO(b'{"ok":false,"error_code":400,"description":"PHOTO_INVALID_DIMENSIONS"}'))
        with tempfile.TemporaryDirectory() as outbox, mock.patch.object(telegram_bot, "OUTBOX", outbox):
            Path(outbox, "wide.png").write_bytes(b"\x89PNG data")
            requests, _ = self.ok(["upload", "5", "wide.png"], "", refused, OK)  # a relative name is inside OUTBOX
            self.assertEqual([r.full_url for r in requests], [API + "sendPhoto", API + "sendDocument"])
            with mock.patch.object(telegram_bot.os.path, "getsize", return_value=telegram_bot.PHOTO_MAX + 1):
                requests, _ = self.ok(["upload", "5", "wide.png"])
            self.assertEqual([r.full_url for r in requests], [API + "sendDocument"])
            opener = Opener(urllib.error.URLError("timed out"))
            self.assertEqual(run(["upload", "5", "wide.png"], opener)[0], 1)
            self.assertEqual([r.full_url for r in opener.requests], [API + "sendPhoto"])  # it may be there already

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

    def test_file_is_found_then_downloaded_into_received(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(telegram_bot, "RECEIVED", d):
            path = os.path.realpath(os.path.join(d, "chat5", "got.jpg"))
            requests, out = self.ok(["file", "AgAD", os.path.join("chat5", "got.jpg")], "",
                                    b'{"ok":true,"result":{"file_id":"AgAD","file_path":"photos/file_1.jpg"}}',
                                    b"\xff\xd8 jpeg")
            self.assertEqual((Path(path).read_bytes(), os.listdir(os.path.join(d, "chat5"))), (b"\xff\xd8 jpeg", ["got.jpg"]))
        self.assertEqual(body(requests[0]), {"file_id": "AgAD"})
        self.assertEqual((requests[1].full_url, requests[1].get_method()),
                         ("https://api.telegram.org/file/bot" + SURROGATE + "/photos/file_1.jpg", "GET"))
        self.assertEqual(out["response"], {"ok": True, "result": {"saved_to": path, "bytes": 7}})

    def test_file_without_a_path_and_outside_received(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere, \
                mock.patch.object(telegram_bot, "RECEIVED", d):
            opener = Opener(b'{"ok":true,"result":{"file_id":"AgAD","file_unique_id":"u"}}')
            code, out = run(["file", "AgAD", "x.jpg"], opener)
            self.assertEqual((code, json.loads(out)["response"]["ok"], len(opener.requests)), (1, False, 1))
            for target in (os.path.join(elsewhere, "x.jpg"), "~/.bashrc", ".."):
                opener = Opener()
                self.assertEqual(run(["file", "AgAD", target], opener)[0], 2, target)
                self.assertEqual(opener.requests, [], target)
            self.assertEqual((os.listdir(d), os.listdir(elsewhere)), ([], []))

    def test_webhook_secret_comes_from_the_file_and_is_not_printed(self):
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "tg.secret")
            Path(secret).write_text("s3cret-value\n", encoding="utf-8")
            (request,), out = self.ok(["webhook-set", "https://relay.example/in/tg", secret], "",
                                      b'{"ok":true,"result":true,"description":"Webhook was set"}')
        self.assertEqual(body(request), {"url": "https://relay.example/in/tg", "secret_token": "s3cret-value",
                                         "allowed_updates": ["message", "edited_message"]})
        self.assertNotIn("s3cret", json.dumps(out))
        (request,), _ = self.ok(["webhook-delete"], "", b'{"ok":true,"result":true}')
        self.assertEqual((request.full_url, body(request)), (API + "deleteWebhook", {"drop_pending_updates": False}))

    def test_bad_input_sends_nothing(self):
        cases = ((["send", "5"], ""), (["send", "5", "abc"], "hi"), (["send", "5", "²"], "hi"),
                 (["send", "5/x"], "hi"), (["send", "/9"], "hi"), (["photo", "5", "x.png", "x"], ""),
                 (["react", "5", "x"], ""), (["react", "5", "５"], ""),
                 (["webhook-set", "https://a.example", "/no/such/file"], ""),
                 (["getUpdates"], ""), (["deleteWebhook"], ""), (["info", "extra"], ""), ([], ""))
        for args, stdin in cases:
            opener = Opener()
            self.assertEqual(run(args, opener, stdin)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_credential_failure_is_reported_as_not_sent(self):
        def broken(name):
            raise RuntimeError("authd returned HTTP 404: missing credential")
        for entry in (broken, lambda name: None):
            opener = Opener()
            with mock.patch.object(telegram_bot, "dynamic_credential_entry", entry):
                code, out = run(["typing", "5"], opener)
            self.assertEqual((code, json.loads(out)["response"]["not_sent"]), (1, True))
            self.assertEqual(opener.requests, [])

    def test_network_failure_reports_null_status(self):
        code, out = run(["typing", "5"], Opener(urllib.error.URLError("timed out")))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"status": None, "response": {"error": "URLError: <urlopen error timed out>"}})


if __name__ == "__main__":
    unittest.main()
