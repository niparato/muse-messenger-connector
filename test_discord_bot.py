"""Checks the requests discord_bot.py sends to Discord.

Run: python -m unittest discover -s <this folder> -p "test_*.py"
dynamic_credentials exists only on the Muse VM, so a fake puts a surrogate in the header.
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

SURROGATE = "hsurr:discord"
used = []


def add_surrogate(request, name, *, allowed_hosts):
    used.append((name, allowed_hosts))
    request.add_header("Authorization", SURROGATE)


fake = types.ModuleType("dynamic_credentials")
fake.add_surrogate_to_request = add_surrogate
sys.modules["dynamic_credentials"] = fake
sys.path.insert(0, str(Path(__file__).parent / "custom.discord-bot" / "bin"))
import discord_bot  # noqa: E402

API = "https://discord.com/api/v10"
NO_PINGS = {"parse": []}


class Response(io.BytesIO):
    headers = {}

    def __init__(self, status, body):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    """Answers each request in turn with (status, body), or raises it when it is an exception."""

    def __init__(self, *answers):
        self.requests, self.answers = [], list(answers) or [(200, b'{"id":"1"}')]

    def open(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return Response(*answer)


def run(args, opener, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(discord_bot.urllib.request, "build_opener", return_value=opener), \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
        code = discord_bot.main(["discord_bot.py"] + args)
    return code, out.getvalue()


def summary(request):
    data = json.loads(request.data) if request.data and request.data[:1] == b"{" else request.data
    return request.get_method(), request.full_url, data


class DiscordBotTest(unittest.TestCase):
    def setUp(self):
        used.clear()

    def ok(self, args, stdin="", *answers):
        opener = Opener(*answers)
        code, out = run(args, opener, stdin)
        self.assertEqual(code, 0, out)
        return opener.requests, json.loads(out)

    def test_info_uses_the_bot_token_and_the_user_agent(self):
        (request,), _ = self.ok(["info"])
        self.assertEqual(summary(request), ("GET", API + "/users/@me", None))
        self.assertEqual(request.get_header("Authorization"), SURROGATE)
        self.assertEqual(request.get_header("User-agent"), "DiscordBot (custom.discord-bot, 1.0)")
        self.assertEqual(used, [("custom.discord-bot", ["discord.com"])])

    def test_reply_edits_the_deferred_answer_then_follows_up_without_the_bot_token(self):
        requests, out = self.ok(["reply", "123", "tok/en"], "a" * 2010)
        base = API + "/webhooks/123/tok%2Fen"
        self.assertEqual([summary(r) for r in requests], [
            ("PATCH", base + "/messages/@original", {"content": "a" * 2000, "allowed_mentions": NO_PINGS}),
            ("POST", base, {"content": "a" * 10, "allowed_mentions": NO_PINGS})])
        self.assertEqual([r.get_header("Authorization") for r in requests], [None, None])
        self.assertEqual(used, [])
        self.assertEqual((out["sent"], out["chunks"]), (2, 2))

    def test_ephemeral_reply_keeps_follow_ups_private(self):
        requests, _ = self.ok(["reply", "123", "tok", "ephemeral"], "b" * 2001)
        self.assertNotIn("flags", summary(requests[0])[2])
        self.assertEqual(summary(requests[1])[2]["flags"], 64)

    def test_send_replies_with_the_first_piece_only(self):
        requests, _ = self.ok(["send", "55", "77"], "c" * 2001)
        self.assertEqual([summary(r) for r in requests], [
            ("POST", API + "/channels/55/messages", {"content": "c" * 2000, "allowed_mentions": NO_PINGS,
                                                    "message_reference": {"message_id": "77", "fail_if_not_exists": False}}),
            ("POST", API + "/channels/55/messages", {"content": "c", "allowed_mentions": NO_PINGS})])

    def test_dm_opens_the_channel_then_sends(self):
        requests, _ = self.ok(["dm", "42"], "やあ", (200, b'{"id":"999"}'), (200, b'{"id":"1"}'))
        self.assertEqual([summary(r) for r in requests], [
            ("POST", API + "/users/@me/channels", {"recipient_id": "42"}),
            ("POST", API + "/channels/999/messages", {"content": "やあ", "allowed_mentions": NO_PINGS})])

    def test_upload_sends_the_file_as_multipart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.png")
            Path(path).write_bytes(b"\x89PNG data")
            (request,), _ = self.ok(["upload", "55", path])
        self.assertEqual((request.get_method(), request.full_url), ("POST", API + "/channels/55/messages"))
        self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
        self.assertIn(b'"attachments": [{"id": 0, "filename": "out.png"}]', request.data)
        self.assertIn(b'name="files[0]"; filename="out.png"\r\nContent-Type: image/png\r\n\r\n\x89PNG data\r\n',
                      request.data)

    def test_typing_and_reactions_accept_an_empty_204(self):
        for args, method, url in ((["typing", "55"], "POST", API + "/channels/55/typing"),
                                  (["react", "55", "77", "👀"], "PUT",
                                   API + "/channels/55/messages/77/reactions/%F0%9F%91%80/@me"),
                                  (["react", "55", "77", "blob:123"], "PUT",
                                   API + "/channels/55/messages/77/reactions/blob:123/@me")):
            (request,), out = self.ok(args, "", (204, b""))
            self.assertEqual((request.get_method(), request.full_url, request.data), (method, url, b""))
            self.assertEqual(out, {"status": 204, "response": {}})

    def test_profile(self):
        (request,), _ = self.ok(["profile", "42"])
        self.assertEqual(summary(request), ("GET", API + "/users/42", None))

    def test_file_downloads_only_from_the_cdn(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.png")
            (request,), out = self.ok(["file", "https://cdn.discordapp.com/attachments/1/2/a.png?ex=1", path], "",
                                      (200, b"png bytes"))
            self.assertEqual(Path(path).read_bytes(), b"png bytes")
        self.assertIsNone(request.get_header("Authorization"))
        self.assertEqual(out["response"], {"saved_to": path, "bytes": 9})

    def test_bad_input_sends_nothing(self):
        cases = ((["send", "55"], ""), (["send", "general"], "hi"), (["reply", "123", "tok", "public"], "hi"),
                 (["react", "55", "77"], ""), (["upload", "55", "/no/such/file"], ""),
                 (["file", "https://example.com/a.png", "x"], ""), (["file", "http://cdn.discordapp.com/a", "x"], ""),
                 (["delete", "55"], ""), ([], ""))
        for args, stdin in cases:
            opener = Opener()
            self.assertEqual(run(args, opener, stdin)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_errors(self):
        error = urllib.error.HTTPError(API, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"401: Unauthorized","code":0}'))
        code, out = run(["info"], Opener(error))
        self.assertEqual((code, json.loads(out)), (1, {"status": 401, "response": {"message": "401: Unauthorized", "code": 0}}))
        code, out = run(["typing", "55"], Opener(urllib.error.URLError("timed out")))
        self.assertEqual((code, json.loads(out)), (1, {"status": None, "response": {"error": "URLError: <urlopen error timed out>"}}))


if __name__ == "__main__":
    unittest.main()
