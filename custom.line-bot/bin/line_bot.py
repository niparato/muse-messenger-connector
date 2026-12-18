#!/usr/bin/env python3
"""LINE helper for the custom.line-bot connector: the basic things a chat bot does.

The channel access token is never read directly: dynamic_credentials places a
surrogate on the request and Muse swaps in the real credential only for
requests to the registered hosts, api.line.me and api-data.line.me.

Usage:
  line_bot.py reply <replyToken> < messages.json -> POST /v2/bot/message/reply
  line_bot.py push <userId> < messages.json      -> POST /v2/bot/message/push
      messages.json: a JSON array of 1 to 5 LINE message objects (text, sticker, image ...)
  line_bot.py mark-read <markAsReadToken>        -> POST /v2/bot/chat/markAsRead
  line_bot.py loading <userId> <seconds>         -> POST /v2/bot/chat/loading/start (5, 10, ... 60)
  line_bot.py profile <userId>                   -> GET /v2/bot/profile/{userId}
  line_bot.py content <messageId> <outputPath>   -> GET api-data.line.me/v2/bot/message/{id}/content
  line_bot.py info                               -> GET /v2/bot/info (connection check)
"""
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

API = "https://api.line.me"
DATA = "https://api-data.line.me"
PROVIDER = "custom.line-bot"
HOSTS = ["api.line.me", "api-data.line.me"]
LOADING_SECONDS = {str(s) for s in range(5, 61, 5)}  # the only values LINE accepts


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def send(url, body=None, save_to=None):
    """Call LINE (POST with a body, else GET) and return (status, payload).

    With save_to, a successful response body is streamed into that file instead.
    """
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="GET" if data is None else "POST")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    add_surrogate_to_request(request, PROVIDER, allowed_hosts=HOSTS)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=60) as response:
            if save_to is None:
                return response.status, read_json_response(response)
            with open(save_to, "wb") as f:
                shutil.copyfileobj(response, f)
                size = f.tell()
            return response.status, {"saved_to": save_to, "bytes": size,
                                      "content_type": response.headers.get("Content-Type")}
    except urllib.error.HTTPError as e:
        try:
            payload = read_json_response(e)
        except Exception:
            # The body only adds detail to the report; the status code already says it failed.
            payload = {}
        return e.code, payload
    except (OSError, RuntimeError) as e:
        # No answer from LINE (timeout, network, refused redirect, credential helper):
        # status None tells the caller the message may or may not have been delivered.
        return None, {"error": f"{type(e).__name__}: {e}"}


def read_messages():
    """Messages come as a JSON array on stdin, so the text needs no shell quoting."""
    if sys.stdin is None or sys.stdin.isatty():  # None when started with no stdin at all
        return None
    try:
        messages = json.loads(sys.stdin.read())
    except ValueError:
        return None
    if isinstance(messages, list) and 1 <= len(messages) <= 5 and all(
            isinstance(m, dict) and isinstance(m.get("type"), str) for m in messages):
        return messages
    return None


def usage(problem):
    print(problem + "\n" + __doc__, file=sys.stderr)
    return 2


def main(argv):
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    quote = lambda s: urllib.parse.quote(s, safe="")
    if cmd in ("reply", "push") and len(args) == 1:
        messages = read_messages()
        if messages is None:
            return usage("send 1 to 5 LINE message objects as a JSON array on stdin")
        key = "replyToken" if cmd == "reply" else "to"
        status, payload = send(f"{API}/v2/bot/message/{cmd}", {key: args[0], "messages": messages})
    elif cmd == "mark-read" and len(args) == 1:
        status, payload = send(API + "/v2/bot/chat/markAsRead", {"markAsReadToken": args[0]})
    elif cmd == "loading" and len(args) == 2:
        if args[1] not in LOADING_SECONDS:
            return usage("seconds must be one of 5, 10, 15 ... 60")
        status, payload = send(API + "/v2/bot/chat/loading/start",
                               {"chatId": args[0], "loadingSeconds": int(args[1])})
    elif cmd == "profile" and len(args) == 1:
        status, payload = send(f"{API}/v2/bot/profile/{quote(args[0])}")
    elif cmd == "content" and len(args) == 2:
        status, payload = send(f"{DATA}/v2/bot/message/{quote(args[0])}/content", save_to=args[1])
    elif cmd == "info" and not args:
        status, payload = send(API + "/v2/bot/info")
    else:
        return usage("unknown command or wrong arguments: " + " ".join(argv[1:]))
    print(json.dumps({"status": status, "response": payload}, ensure_ascii=False))
    return 0 if status is not None and 200 <= status < 300 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
