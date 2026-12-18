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
  line_bot.py content <messageId> <name|path>    -> GET api-data.line.me/.../content into ~/workspace/received
  line_bot.py info                               -> GET /v2/bot/info (connection check)
"""
import http.client
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

API = "https://api.line.me"
DATA = "https://api-data.line.me"
PROVIDER = "custom.line-bot"
HOSTS = ["api.line.me", "api-data.line.me"]
LOADING_SECONDS = {str(s) for s in range(5, 61, 5)}  # the only values LINE accepts
RECEIVED = os.path.expanduser("~/workspace/received")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def parse(body):
    """JSON body, {} for an empty one, or the start of a body that is not JSON."""
    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {"text": body[:500].decode("utf-8", "replace")}


def read_quietly(response):
    try:
        return response.read()
    except (OSError, http.client.HTTPException):
        # The body only adds detail to an error report; the status code already says it failed.
        return b""


def save(response, path):
    """Stream the body to path through a .part file, so a broken download never looks finished."""
    part = path + ".part"
    try:
        with open(part, "wb") as f:
            shutil.copyfileobj(response, f)
            size = f.tell()
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    return {"saved_to": path, "bytes": size, "content_type": response.headers.get("Content-Type")}


def send(url, body=None, save_to=None):
    """Call LINE (POST with a body, else GET) and return (status, payload).

    status None means no answer came back, so a message may or may not have arrived;
    payload["not_sent"] is True when it stopped before the request left (credential helper).
    With save_to, only a 200 body is saved; LINE answers 202 while a video or audio is being prepared.
    """
    try:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method="GET" if data is None else "POST")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        add_surrogate_to_request(request, PROVIDER, allowed_hosts=HOSTS)
    except (OSError, RuntimeError) as e:
        return None, {"error": f"{type(e).__name__}: {e}", "not_sent": True}
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
            if save_to is None or response.status != 200:
                return response.status, parse(response.read())
            return response.status, save(response, save_to)
    except urllib.error.HTTPError as e:
        return e.code, parse(read_quietly(e))
    except (OSError, RuntimeError, http.client.HTTPException) as e:
        # Timeout, network, refused redirect or a failed save: no full answer came back.
        return None, {"error": f"{type(e).__name__}: {e}"}


def received_path(path):
    """Where a download may be saved: a path inside RECEIVED (a relative path is taken inside it), or None.

    Files from chat users only land in RECEIVED, so a chat message cannot make the bot
    overwrite other VM files (~/.bashrc, skills, keys).
    """
    base, expanded = os.path.realpath(RECEIVED), os.path.expanduser(path)
    real = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(base, expanded))
    try:
        inside = os.path.commonpath([real, base]) == base and real != base
    except ValueError:  # different drives on Windows: certainly not inside
        return None
    if not inside:
        return None
    os.makedirs(os.path.dirname(real), exist_ok=True)
    return real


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
        save_to = received_path(args[1])
        if save_to is None:
            return usage("files are saved only inside " + RECEIVED)
        status, payload = send(f"{DATA}/v2/bot/message/{quote(args[0])}/content", save_to=save_to)
    elif cmd == "info" and not args:
        status, payload = send(API + "/v2/bot/info")
    else:
        # The arguments are not echoed: a replyToken or markAsReadToken among them would end up in logs.
        return usage(f"unknown command or wrong arguments: {cmd} ({len(args)} arguments)")
    print(json.dumps({"status": status, "response": payload}, ensure_ascii=False))
    if cmd == "content":  # 202 means "still being prepared": nothing was saved
        return 0 if status == 200 else 1
    return 0 if status is not None and 200 <= status < 300 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
