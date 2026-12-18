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
OK = (200, b'{"id":"1"}')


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
        self.requests, self.answers = [], list(answers) or [OK]

    def open(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return Response(*answer)


def run(args, opener, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(discord_bot.urllib.request, "build_opener", return_value=opener), \
            mock.patch.object(discord_bot.time, "sleep") as sleep, \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
        code = discord_bot.main(["discord_bot.py"] + args)
    run.slept = [c.args[0] for c in sleep.call_args_list]
    run.err = err.getvalue()
    return code, out.getvalue()


def summary(request):
    data = json.loads(request.data) if request.data and request.data[:1] == b"{" else request.data
    return request.get_method(), request.full_url, data


def utf16(text):
    return len(text.encode("utf-16-le")) // 2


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
            ("PATCH", base + "/messages/@original", {"content": "a" * 1996, "allowed_mentions": NO_PINGS}),
            ("POST", base, {"content": "a" * 14, "allowed_mentions": NO_PINGS})])
        self.assertEqual([r.get_header("Authorization") for r in requests], [None, None])
        self.assertEqual(used, [])
        self.assertEqual((out["sent"], out["chunks"]), (2, 2))

    def test_ephemeral_reply_keeps_follow_ups_private(self):
        requests, _ = self.ok(["reply", "123", "tok", "ephemeral"], "b" * 2001)
        self.assertNotIn("flags", summary(requests[0])[2])
        self.assertEqual(summary(requests[1])[2]["flags"], 64)

    def test_send_cuts_after_a_newline_and_reopens_a_code_block_with_its_language(self):
        text = "見て\n```python\n" + "print('x')\n" * 300 + "```\n終わり"
        requests, out = self.ok(["send", "55"], text)
        contents = [summary(r)[2]["content"] for r in requests]
        self.assertTrue(all(summary(r)[:2] == ("POST", API + "/channels/55/messages") for r in requests))
        self.assertEqual(len(contents), 2)
        self.assertTrue(contents[0].endswith("print('x')\n```"))
        self.assertTrue(contents[1].startswith("```python\nprint('x')"))
        self.assertTrue(contents[1].endswith("```\n終わり"))
        self.assertEqual([c.count("```") % 2 for c in contents], [0, 0])
        self.assertTrue(all(utf16(c) <= 2000 for c in contents))
        self.assertEqual((out["sent"], out["chunks"]), (2, 2))

    def test_backticks_inside_a_line_never_open_a_block(self):
        for text in ("a" * 1990 + " ```x``` " + "b" * 1990 + " c" * 600,  # a piece may begin at ```x```
                     "```x```\n" + "a " * 1500):                          # a one-line code block
            pieces = discord_bot.split_text(text, 2000)
            self.assertEqual({reopen for _, reopen, _ in pieces}, {""})
            self.assertTrue(all(utf16(p) <= 2000 for _, _, p in pieces))

    def test_a_long_fence_line_is_reopened_short(self):
        pieces = discord_bot.split_text("```" + "p" * 2100 + "\ncode\n" * 400 + "```", 2000)
        self.assertTrue(all(utf16(p) <= 2000 for _, _, p in pieces))
        self.assertEqual({reopen for _, reopen, _ in pieces[1:]}, {"```" + "p" * 20 + "\n"})
        self.assertLess(len(pieces), 5)

    def test_a_hard_cut_never_splits_a_run_of_backticks(self):
        # room is 1996 (4 kept for a closing fence), so the window ends between the 2nd and 3rd backtick
        pieces = discord_bot.split_text("a" * 1994 + "```" + "b" * 10, 2000)
        self.assertEqual([p for _, _, p in pieces], ["a" * 1994, "```" + "b" * 10])

    def test_unsent_rest_reopens_the_code_block_and_followup_never_edits(self):
        def too_many(wait):
            data = json.dumps({"message": "You are being rate limited.", "retry_after": wait, "global": False})
            return urllib.error.HTTPError(API, 429, "Too Many Requests", {}, io.BytesIO(data.encode()))
        text = "```js\n" + "x();\n" * 600 + "```"
        code, out = run(["reply", "123", "tok"], Opener(OK, too_many(60)), text)
        out = json.loads(out)
        self.assertEqual((code, out["sent"]), (1, 1))
        self.assertTrue(out["unsent"].startswith("```js\nx();"))
        self.assertTrue(out["unsent"].endswith("x();\n```"))
        self.assertTrue(out["original_edited"])
        requests, _ = self.ok(["followup", "123", "tok"], out["unsent"])
        self.assertEqual({r.get_method() for r in requests}, {"POST"})
        self.assertTrue(all(r.full_url == API + "/webhooks/123/tok" for r in requests))

    def test_a_failed_first_edit_says_the_thinking_message_is_still_there(self):
        error = urllib.error.HTTPError(API, 429, "Too Many Requests", {},
                                       io.BytesIO(b'{"message":"slow down","retry_after":45,"global":false}'))
        code, out = run(["reply", "123", "tok"], Opener(error), "hello")
        out = json.loads(out)
        self.assertEqual((code, out["sent"], out["original_edited"], out["unsent"]), (1, 0, False, "hello"))

    def test_usage_errors_do_not_echo_the_interaction_token(self):
        code, _ = run(["reply", "123", "SECRET-TOKEN", "ephemral"], Opener(), "hi")
        self.assertEqual(code, 2)
        self.assertNotIn("SECRET-TOKEN", run.err)
        self.assertIn("reply (3 arguments)", run.err)

    def test_emoji_count_twice(self):
        requests, _ = self.ok(["send", "55"], "😀" * 1500)
        self.assertEqual([utf16(summary(r)[2]["content"]) for r in requests], [1996, 1004])

    def test_a_short_429_is_waited_out_and_a_long_one_hands_back_the_rest(self):
        def too_many(wait):
            data = json.dumps({"message": "You are being rate limited.", "retry_after": wait, "global": False})
            return urllib.error.HTTPError(API, 429, "Too Many Requests", {}, io.BytesIO(data.encode()))
        requests, out = self.ok(["send", "55"], "hi", too_many(0.5), OK)
        self.assertEqual((len(requests), run.slept, out["sent"]), (2, [0.5], 1))
        text = "a" * 1990 + "\n" + "b" * 1990
        opener = Opener(OK, too_many(60), OK)
        code, out = run(["send", "55"], opener, text)
        out = json.loads(out)
        self.assertEqual((code, out["status"], out["sent"], out["unsent"], run.slept), (1, 429, 1, "b" * 1990, []))

    def test_dm_opens_the_channel_then_sends(self):
        requests, _ = self.ok(["dm", "42"], "やあ", (200, b'{"id":"999"}'), OK)
        self.assertEqual([summary(r) for r in requests], [
            ("POST", API + "/users/@me/channels", {"recipient_id": "42"}),
            ("POST", API + "/channels/999/messages", {"content": "やあ", "allowed_mentions": NO_PINGS})])
        code, out = run(["dm", "42"], Opener((200, b"{}")), "やあ")
        self.assertEqual((code, json.loads(out)["response"]["not_sent"]), (1, True))

    def test_upload_only_from_the_outbox(self):
        with tempfile.TemporaryDirectory() as outbox, tempfile.TemporaryDirectory() as elsewhere, \
                mock.patch.object(discord_bot, "OUTBOX", outbox):
            Path(outbox, "out.png").write_bytes(b"\x89PNG data")
            Path(elsewhere, "id_ed25519").write_text("key", encoding="utf-8")
            (request,), _ = self.ok(["upload", "55", os.path.join(outbox, "out.png")])
            self.assertEqual((request.get_method(), request.full_url), ("POST", API + "/channels/55/messages"))
            self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
            self.assertIn(b'"attachments": [{"id": 0, "filename": "out.png"}]', request.data)
            self.assertIn(b'name="files[0]"; filename="out.png"\r\nContent-Type: image/png\r\n\r\n\x89PNG data\r\n',
                          request.data)
            self.assertEqual(discord_bot.safe_name('a"b\r\n.txt'), "a_b__.txt")
            opener = Opener()
            self.assertEqual(run(["upload", "55", os.path.join(elsewhere, "id_ed25519")], opener)[0], 2)
            self.assertEqual(opener.requests, [])

    def test_typing_accepts_an_empty_204(self):
        (request,), out = self.ok(["typing", "55"], "", (204, b""))
        self.assertEqual((request.get_method(), request.full_url, request.data), ("POST", API + "/channels/55/typing", b""))
        self.assertEqual(out, {"status": 204, "response": {}})

    def test_profile(self):
        (request,), _ = self.ok(["profile", "42"])
        self.assertEqual(summary(request), ("GET", API + "/users/42", None))

    def test_register_puts_the_muse_command_with_the_bot_token(self):
        for args, where in ((["register", "456"], "/applications/456/commands"),
                            (["register", "456", "789"], "/applications/456/guilds/789/commands")):
            (request,), _ = self.ok(args, "", (200, b'[{"id":"1","name":"muse"}]'))
            self.assertEqual((request.get_method(), request.full_url), ("PUT", API + where))
            self.assertEqual(request.get_header("Authorization"), SURROGATE)
            (command,) = json.loads(request.data)
            self.assertEqual((command["name"], command["options"][0]["name"]), ("muse", "text"))
            self.assertNotIn("integration_types", command)  # the app's own install settings decide

    def test_bad_input_sends_nothing(self):
        cases = ((["send", "55"], ""), (["send", "55"], " \n\t"), (["send", "general"], "hi"),
                 (["send", "55", "77"], "hi"), (["profile", "１２３"], ""), (["typing", "5²"], ""),
                 (["reply", "123", "tok", "public"], "hi"), (["react", "55", "77", "👀"], ""),
                 (["file", "https://cdn.discordapp.com/a.png", "x"], ""), (["delete", "55"], ""), ([], ""))
        for args, stdin in cases:
            opener = Opener()
            self.assertEqual(run(args, opener, stdin)[0], 2, args)
            self.assertEqual(opener.requests, [], args)

    def test_errors(self):
        error = urllib.error.HTTPError(API, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"401: Unauthorized","code":0}'))
        code, out = run(["info"], Opener(error))
        self.assertEqual((code, json.loads(out)), (1, {"status": 401, "response": {"message": "401: Unauthorized", "code": 0}}))

        class Unreadable(io.BytesIO):
            def read(self, *args):
                raise TimeoutError("timed out")
        code, out = run(["info"], Opener(urllib.error.HTTPError(API, 502, "Bad Gateway", {}, Unreadable())))
        self.assertEqual((code, json.loads(out)), (1, {"status": 502, "response": {}}))
        code, out = run(["typing", "55"], Opener(urllib.error.URLError("timed out")))
        self.assertEqual((code, json.loads(out)), (1, {"status": None, "response": {"error": "URLError: <urlopen error timed out>"}}))

    def test_credential_failure_is_reported_as_not_sent(self):
        def broken(request, name, *, allowed_hosts):
            raise RuntimeError("authd returned HTTP 404: missing credential")
        opener = Opener()
        with mock.patch.object(discord_bot, "add_surrogate_to_request", broken):
            code, out = run(["send", "55"], opener, "hi")
        out = json.loads(out)
        self.assertEqual((code, out["response"]["not_sent"], out["sent"], out["unsent"]), (1, True, 0, "hi"))
        self.assertEqual(opener.requests, [])


if __name__ == "__main__":
    unittest.main()
