#!/usr/bin/env python3
"""Discord helper for the custom.discord-bot connector: the basic things a chat bot does.

Two kinds of calls:
- reply answers a slash-command interaction with that interaction's own token (no bot token).
- Every other command uses the bot token. It is registered with the placement
  custom_header:Authorization and stored as the whole "Bot <token>" value, because Muse
  swaps the surrogate only when it is the entire header value ("Bot " + surrogate gets 401).

Usage:
  discord_bot.py info                                          -> GET /users/@me (connection check)
  discord_bot.py reply <applicationId> <interactionToken> [ephemeral] < text
      -> edit the deferred answer (PATCH .../messages/@original); more text goes out as follow-ups
  discord_bot.py send <channelId> [<replyToMessageId>] < text  -> POST /channels/{id}/messages
  discord_bot.py upload <channelId> <path>                     -> POST /channels/{id}/messages with the file
  discord_bot.py dm <userId> < text                            -> open the DM channel, then send
  discord_bot.py typing <channelId>                            -> POST /channels/{id}/typing
  discord_bot.py react <channelId> <messageId> <emoji>         -> PUT .../reactions/{emoji}/@me
  discord_bot.py profile <userId>                              -> GET /users/{id}
  discord_bot.py file <attachmentUrl> <outputPath>             -> download from Discord's CDN
"""
import json
import mimetypes
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

API = "https://discord.com/api/v10"
CREDENTIAL = "custom.discord-bot"
HOSTS = ["discord.com"]
CDN_HOSTS = {"cdn.discordapp.com", "media.discordapp.net"}
CHUNK = 2000  # Discord's limit for message content
# Discord may block HTTP clients whose User-Agent is not "DiscordBot (url, version)".
USER_AGENT = "DiscordBot (custom.discord-bot, 1.0)"
NO_PINGS = {"parse": []}  # text never turns into @everyone, role or user pings


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def q(value):
    return urllib.parse.quote(value, safe="")


def multipart(payload, path):
    """multipart/form-data body with payload_json and the file as files[0]."""
    boundary = uuid.uuid4().hex
    filename = os.path.basename(path).replace('"', "_").replace("\r", "_").replace("\n", "_")
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, "multipart/form-data; boundary=" + boundary


def request(method, url, payload=None, *, token=True, upload=None):
    """Build a request; token=False for interaction webhooks and the CDN, which take no bot token."""
    headers = {"User-Agent": USER_AGENT}
    if upload:
        data, headers["Content-Type"] = multipart(payload, upload)
    elif payload is not None:
        data, headers["Content-Type"] = json.dumps(payload).encode("utf-8"), "application/json"
    else:
        data = None if method == "GET" else b""  # an empty body still sends Content-Length: 0
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if token:
        add_surrogate_to_request(req, CREDENTIAL, allowed_hosts=HOSTS)
    return req


def parse(body):
    """Discord answers JSON, or nothing at all (204) for typing and reactions."""
    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {"text": body[:500].decode("utf-8", "replace")}


def send(req, save_to=None):
    """Open the request and return (status, payload); status None means no answer came back."""
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as response:
            if save_to is None:
                return response.status, parse(response.read())
            with open(save_to, "wb") as f:
                shutil.copyfileobj(response, f)
                return response.status, {"saved_to": save_to, "bytes": f.tell()}
    except urllib.error.HTTPError as e:
        return e.code, parse(e.read())
    except (OSError, RuntimeError) as e:
        # Timeout, network or credential-helper failure: the request may or may not have arrived.
        return None, {"error": f"{type(e).__name__}: {e}"}


def ok(status):
    return status is not None and 200 <= status < 300


def send_text(make_request, text):
    """Send text in 2000-character pieces; make_request(index, piece) builds each request."""
    pieces = [text[i:i + CHUNK] for i in range(0, len(text), CHUNK)]
    done = 0
    for i, piece in enumerate(pieces):
        status, payload = send(make_request(i, piece))
        if not ok(status):
            break
        done += 1
    return status, payload, {"sent": done, "chunks": len(pieces)}


def read_text():
    if sys.stdin is None or sys.stdin.isatty():  # None when started with no stdin at all
        return ""
    return sys.stdin.read().rstrip("\n")


def usage(problem):
    print(problem + "\n" + __doc__, file=sys.stderr)
    return 2


def ids(*values):
    """Discord ids (snowflakes) are digits only."""
    return all(v.isdigit() for v in values)


def main(argv):
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    progress = None
    if cmd in ("reply", "send", "dm"):
        text = read_text()
        if not text:
            return usage("send the text on stdin")
    if cmd == "info" and not args:
        status, payload = send(request("GET", API + "/users/@me"))
    elif cmd == "reply" and len(args) in (2, 3) and ids(args[0]) and args[1] \
            and (len(args) == 2 or args[2] == "ephemeral"):
        base = f"{API}/webhooks/{args[0]}/{q(args[1])}"

        def make(i, piece):
            body = {"content": piece, "allowed_mentions": NO_PINGS}
            if i == 0:  # the deferred "thinking..." answer becomes the first piece
                return request("PATCH", base + "/messages/@original", body, token=False)
            if len(args) == 3:  # follow-ups are public unless flagged, even after an ephemeral answer
                body["flags"] = 64
            return request("POST", base, body, token=False)
        status, payload, progress = send_text(make, text)
    elif cmd == "send" and len(args) in (1, 2) and ids(*args):
        def make(i, piece):
            body = {"content": piece, "allowed_mentions": NO_PINGS}
            if i == 0 and len(args) == 2:
                body["message_reference"] = {"message_id": args[1], "fail_if_not_exists": False}
            return request("POST", f"{API}/channels/{args[0]}/messages", body)
        status, payload, progress = send_text(make, text)
    elif cmd == "dm" and len(args) == 1 and ids(args[0]):
        status, payload = send(request("POST", API + "/users/@me/channels", {"recipient_id": args[0]}))
        if ok(status):
            channel = payload["id"]
            status, payload, progress = send_text(
                lambda i, piece: request("POST", f"{API}/channels/{channel}/messages",
                                         {"content": piece, "allowed_mentions": NO_PINGS}), text)
    elif cmd == "upload" and len(args) == 2 and ids(args[0]):
        if not os.path.isfile(args[1]):
            return usage("not a file: " + args[1])
        payload = {"content": "", "allowed_mentions": NO_PINGS,
                   "attachments": [{"id": 0, "filename": os.path.basename(args[1])}]}
        status, payload = send(request("POST", f"{API}/channels/{args[0]}/messages", payload, upload=args[1]))
    elif cmd == "typing" and len(args) == 1 and ids(args[0]):
        status, payload = send(request("POST", f"{API}/channels/{args[0]}/typing"))
    elif cmd == "react" and len(args) == 3 and ids(args[0], args[1]) and args[2]:
        emoji = urllib.parse.quote(args[2], safe=":")  # a custom emoji is name:id
        status, payload = send(request("PUT", f"{API}/channels/{args[0]}/messages/{args[1]}/reactions/{emoji}/@me"))
    elif cmd == "profile" and len(args) == 1 and ids(args[0]):
        status, payload = send(request("GET", f"{API}/users/{args[0]}"))
    elif cmd == "file" and len(args) == 2:
        parts = urllib.parse.urlsplit(args[0])
        if parts.scheme != "https" or parts.hostname not in CDN_HOSTS:
            return usage("only https attachment URLs on " + ", ".join(sorted(CDN_HOSTS)))
        status, payload = send(request("GET", args[0], token=False), save_to=args[1])
    else:
        return usage("unknown command or wrong arguments: " + " ".join(argv[1:]))
    result = {"status": status, "response": payload}
    if progress is not None:
        result.update(progress)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if ok(status) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
