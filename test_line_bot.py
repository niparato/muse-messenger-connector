"""Checks the requests line_bot.py sends to LINE.

Run: python -m unittest discover -s <this folder> -p "test_*.py"
dynamic_credentials exists only on the Muse VM, so a fake records what the helper asks of it.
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

surrogates = []
fake = types.ModuleType("dynamic_credentials")
fake.add_surrogate_to_request = lambda request, provider, allowed_hosts: surrogates.append((provider, allowed_hosts))
fake.read_json_response = lambda response: json.loads(response.read() or b"{}")
sys.modules["dynamic_credentials"] = fake
sys.path.insert(0, str(Path(__file__).parent / "custom.line-bot" / "bin"))
import line_bot  # noqa: E402

TWO = [{"type": "text", "text": "了解！\n2 行目"}, {"type": "sticker", "packageId": "446", "stickerId": "1988"}]


class Response(io.BytesIO):
    status = 200
    headers = {"Content-Type": "image/jpeg"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    def __init__(self, body=b"{}", error=None):
        self.requests, self.body, self.error = [], body, error

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:
            raise self.error
        return Response(self.body)


def run(args, opener, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(line_bot.urllib.request, "build_opener", return_value=opener), \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
        code = line_bot.main(["line_bot.py"] + args)
    return code, out.getvalue()


class LineBotTest(unittest.TestCase):
    def setUp(self):
        surrogates.clear()

    def sent(self, args, stdin="", body=b"{}"):
        """Run one command that must succeed and return its single request."""
        opener = Opener(body)
        code, out = run(args, opener, stdin)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["status"], 200)
        (request,) = opener.requests
        self.assertEqual(surrogates, [("custom.line-bot", ["api.line.me", "api-data.line.me"])])
        return request

    def check_post(self, request, url, body):
        self.assertEqual((request.full_url, request.get_method()), (url, "POST"))
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), body)

    def test_reply_sends_text_and_sticker_together(self):
        request = self.sent(["reply", "TOKEN"], json.dumps(TWO))
        self.check_post(request, "https://api.line.me/v2/bot/message/reply", {"replyToken": "TOKEN", "messages": TWO})

    def test_push(self):
        request = self.sent(["push", "U123"], json.dumps(TWO[:1]))
        self.check_post(request, "https://api.line.me/v2/bot/message/push", {"to": "U123", "messages": TWO[:1]})

    def test_mark_read(self):
        request = self.sent(["mark-read", "READ"])
        self.check_post(request, "https://api.line.me/v2/bot/chat/markAsRead", {"markAsReadToken": "READ"})

    def test_loading(self):
        request = self.sent(["loading", "U123", "30"])
        self.check_post(request, "https://api.line.me/v2/bot/chat/loading/start", {"chatId": "U123", "loadingSeconds": 30})

    def test_profile_quotes_the_id(self):
        request = self.sent(["profile", "U1/../x"])
        self.assertEqual((request.full_url, request.get_method()), ("https://api.line.me/v2/bot/profile/U1%2F..%2Fx", "GET"))

    def test_info(self):
        request = self.sent(["info"], body=b'{"displayName":"bot"}')
        self.assertEqual((request.full_url, request.get_method()), ("https://api.line.me/v2/bot/info", "GET"))

    def test_content_is_saved_inside_received(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(line_bot, "RECEIVED", d):
            path = os.path.realpath(os.path.join(d, "photo.jpg"))
            opener = Opener(b"\xff\xd8 jpeg bytes")
            code, out = run(["content", "325708", "photo.jpg"], opener)  # a bare name goes into RECEIVED
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["response"], {"saved_to": path, "bytes": 13, "content_type": "image/jpeg"})
            self.assertEqual(Path(path).read_bytes(), b"\xff\xd8 jpeg bytes")
            self.assertEqual(opener.requests[0].full_url, "https://api-data.line.me/v2/bot/message/325708/content")

    def test_usage_errors_do_not_echo_tokens(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO("")), redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(line_bot.main(["line_bot.py", "mark-read", "SECRET-READ-TOKEN", "extra"]), 2)
        self.assertNotIn("SECRET-READ-TOKEN", err.getvalue())

    def test_content_is_never_saved_outside_received(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere, \
                mock.patch.object(line_bot, "RECEIVED", d):
            for target in (os.path.join(elsewhere, "x.jpg"), os.path.join(d, "..", "x.jpg"), "~/.bashrc", ".", ".."):
                opener = Opener()
                self.assertEqual(run(["content", "325708", target], opener)[0], 2, target)
                self.assertEqual(opener.requests, [], target)
            self.assertEqual(os.listdir(elsewhere), [])

    def test_bad_input_sends_nothing(self):
        cases = [
            (["reply", "TOKEN"], ""),                                   # nothing on stdin
            (["reply", "TOKEN"], "こんにちは"),                          # not JSON
            (["reply", "TOKEN"], "[]"),                                 # no message
            (["push", "U1"], json.dumps([{"type": "text", "text": "a"}] * 6)),  # more than 5
            (["push", "U1"], json.dumps([{"text": "no type"}])),
            (["loading", "U1", "7"], ""),                               # not a multiple of 5
            (["loading", "U1", "65"], ""),
            (["broadcast"], json.dumps(TWO)),                           # deliberately absent
            (["quota"], ""),
            (["reply"], json.dumps(TWO)),
            ([], ""),
        ]
        for args, stdin in cases:
            opener = Opener()
            self.assertEqual(run(args, opener, stdin)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_no_stdin_at_all_is_a_usage_error(self):
        opener = Opener()
        with mock.patch.object(line_bot.urllib.request, "build_opener", return_value=opener), \
                mock.patch.object(sys, "stdin", None), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(line_bot.main(["line_bot.py", "reply", "TOKEN"]), 2)
        self.assertEqual(opener.requests, [])

    def test_credential_failure_is_reported_as_not_sent(self):
        def broken(request, provider, allowed_hosts):
            raise RuntimeError("authd returned HTTP 404: missing credential")
        opener = Opener()
        with mock.patch.object(line_bot, "add_surrogate_to_request", broken):
            code, out = run(["push", "U1"], opener, json.dumps(TWO[:1]))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["response"],
                         {"error": "RuntimeError: authd returned HTTP 404: missing credential", "not_sent": True})
        self.assertEqual(opener.requests, [])

    def test_content_still_being_prepared_saves_nothing(self):
        class Preparing(Response):
            status = 202
        opener = Opener()
        opener.open = lambda request, timeout: Preparing(b"")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(line_bot, "RECEIVED", d):
            code, out = run(["content", "325708", "video.mp4"], opener)
            self.assertEqual((code, json.loads(out)), (1, {"status": 202, "response": {}}))
            self.assertEqual(os.listdir(d), [])

    def test_broken_download_leaves_no_file(self):
        class Broken(Response):
            def read(self, *args):
                if self.tell():
                    raise ConnectionResetError("reset")
                return super().read(4)
        opener = Opener()
        opener.open = lambda request, timeout: Broken(b"\xff\xd8 jpeg bytes")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(line_bot, "RECEIVED", d):
            code, out = run(["content", "325708", os.path.join(d, "photo.jpg")], opener)
            self.assertEqual((code, json.loads(out)["status"]), (1, None))
            self.assertEqual(os.listdir(d), [])

    def test_empty_success_body_and_unreadable_error_body(self):
        self.assertEqual(json.loads(run(["mark-read", "READ"], Opener(b""))[1]), {"status": 200, "response": {}})

        class Unreadable(io.BytesIO):
            def read(self, *args):
                raise TimeoutError("timed out")
        error = urllib.error.HTTPError("https://api.line.me/v2/bot/info", 502, "Bad Gateway", {}, Unreadable())
        self.assertEqual(json.loads(run(["info"], Opener(error=error))[1]), {"status": 502, "response": {}})

    def test_network_failure_reports_null_status(self):
        code, out = run(["push", "U1"], Opener(error=urllib.error.URLError("timed out")), json.dumps(TWO[:1]))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"status": None, "response": {"error": "URLError: <urlopen error timed out>"}})

    def test_expired_token_reports_400(self):
        body = io.BytesIO(b'{"message":"Invalid reply token"}')
        error = urllib.error.HTTPError("https://api.line.me/v2/bot/message/reply", 400, "Bad Request", {}, body)
        code, out = run(["reply", "OLD"], Opener(error=error), json.dumps(TWO[:1]))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"status": 400, "response": {"message": "Invalid reply token"}})


if __name__ == "__main__":
    unittest.main()
