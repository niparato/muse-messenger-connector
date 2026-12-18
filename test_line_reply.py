"""Checks that line_reply.py sends only the two reply requests.

Run: python -m unittest discover -s <this folder> -p "test_*.py"
dynamic_credentials exists only on the Muse VM, so a fake records what the helper asks of it.
"""
import io
import json
import sys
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
sys.path.insert(0, str(Path(__file__).parent / "custom.line-reply" / "bin"))
import line_reply  # noqa: E402


class Response(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    def __init__(self, error=None):
        self.requests, self.error = [], error

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:
            raise self.error
        return Response(b'{"sentMessages":[{"id":"1"}]}')


def run(args, opener):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(line_reply.urllib.request, "build_opener", return_value=opener), \
            redirect_stdout(out), redirect_stderr(err):
        code = line_reply.main(["line_reply.py"] + args)
    return code, out.getvalue()


class LineReplyTest(unittest.TestCase):
    def setUp(self):
        surrogates.clear()

    def check_sent(self, args, path, key):
        opener = Opener()
        code, out = run(args, opener)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], 200)
        (request,) = opener.requests
        self.assertEqual((request.full_url, request.get_method()), ("https://api.line.me" + path, "POST"))
        self.assertEqual(json.loads(request.data), {key: args[1], "messages": [{"type": "text", "text": args[2]}]})
        self.assertEqual(surrogates, [("custom.line-reply", ["api.line.me"])])

    def test_reply(self):
        self.check_sent(["reply", "TOKEN", "こんにちは\n2 行目"], "/v2/bot/message/reply", "replyToken")

    def test_push(self):
        self.check_sent(["push", "U123", "遅れてごめん"], "/v2/bot/message/push", "to")

    def test_everything_else_is_refused(self):
        for args in (["info"], ["quota"], ["mark-read", "T"], ["loading", "U1", "30"],
                     ["reply-sticker", "T", "1", "2"], ["push-sticker", "U1", "1", "2"],
                     ["content", "1", "out.bin"], ["reply", "TOKEN"], ["broadcast", "a", "b"]):
            opener = Opener()
            self.assertEqual(run(args, opener)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_expired_token_reports_400(self):
        body = io.BytesIO(b'{"message":"Invalid reply token"}')
        error = urllib.error.HTTPError("https://api.line.me/v2/bot/message/reply", 400, "Bad Request", {}, body)
        code, out = run(["reply", "OLD", "hi"], Opener(error))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"status": 400, "response": {"message": "Invalid reply token"}})


if __name__ == "__main__":
    unittest.main()
