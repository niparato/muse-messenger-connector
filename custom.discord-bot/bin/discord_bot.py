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
  discord_bot.py followup <applicationId> <interactionToken> [ephemeral] < text
      -> follow-ups only (POST /webhooks/...), e.g. the unsent rest of a reply
  discord_bot.py send <channelId> < text                       -> POST /channels/{id}/messages
  discord_bot.py dm <userId> < text                            -> open the DM channel, then send
  discord_bot.py upload <channelId> <path>                     -> post a file from ~/workspace/outbox
  discord_bot.py typing <channelId>                            -> POST /channels/{id}/typing
  discord_bot.py profile <userId>                              -> GET /users/{id}
  discord_bot.py register <applicationId> [<guildId>]          -> put the /muse slash command (setup)
"""
import http.client
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

API = "https://discord.com/api/v10"
CREDENTIAL = "custom.discord-bot"
HOSTS = ["discord.com"]
LIMIT = 2000  # message content limit, measured in UTF-16 units to be safe with emoji
OUTBOX = os.path.expanduser("~/workspace/outbox")
MAX_WAIT = 30  # the longest 429 retry_after the helper waits out by itself
# Discord may block HTTP clients whose User-Agent is not "DiscordBot (url, version)".
USER_AGENT = "DiscordBot (custom.discord-bot, 1.0)"
NO_PINGS = {"parse": []}  # text never turns into @everyone, role or user pings
# /muse <text>. integration_types and contexts are left out on purpose: Discord then uses the
# install contexts the app is set up for, while asking for user install (1) on a server-only
# app is refused with 400.
MUSE_COMMAND = {"name": "muse", "type": 1, "description": "Muse に送る",
                "options": [{"type": 3, "name": "text", "description": "送る文", "required": True}]}
DIGITS = re.compile(r"[0-9]+")  # str.isdigit() would also pass "²" and full-width digits
# A code fence: ``` at the start of a line (after up to 3 spaces), then the language name.
FENCE = re.compile(r"[ ]{0,3}```([\w+#.-]{0,20})")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def safe_name(path):
    """The file name as it goes into a multipart header (quotes and line breaks would break it)."""
    return os.path.basename(path).replace('"', "_").replace("\r", "_").replace("\n", "_")


def multipart(payload, path):
    """multipart/form-data body with payload_json and the file as files[0]."""
    boundary = uuid.uuid4().hex
    filename = safe_name(path)
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, "multipart/form-data; boundary=" + boundary


def request(method, url, payload=None, *, token=True, upload=None):
    """Build a request; token=False for interaction webhooks, which take no bot token."""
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
    """JSON body, {} for an empty one (204 for typing), or the start of a body that is not JSON."""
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


def send(make, attempts=3):
    """Build the request with make() and open it; returns (status, payload).

    status None means no answer came back, so a message may or may not have arrived;
    payload["not_sent"] is True when it stopped before the request left (credential, local file).
    A 429 is waited out and retried while Discord asks for at most MAX_WAIT seconds.
    """
    for attempt in range(attempts):
        try:
            req = make()
        except (OSError, RuntimeError) as e:
            return None, {"error": f"{type(e).__name__}: {e}", "not_sent": True}
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as response:
                return response.status, parse(response.read())
        except urllib.error.HTTPError as e:
            payload = parse(read_quietly(e))
            wait = payload.get("retry_after") if isinstance(payload, dict) else None
            if e.code != 429 or not isinstance(wait, (int, float)) or wait > MAX_WAIT or attempt == attempts - 1:
                return e.code, payload
            time.sleep(wait)
        except (OSError, RuntimeError, http.client.HTTPException) as e:
            # Timeout, network or refused redirect: no full answer came back.
            return None, {"error": f"{type(e).__name__}: {e}"}


def ok(status):
    return status is not None and 200 <= status < 300


def utf16(text):
    return len(text.encode("utf-16-le")) // 2


def split_text(text, limit):
    """[(start, reopen, piece)]: pieces of at most `limit` UTF-16 units.

    start is where the piece's own text begins in `text`. reopen is the fence ("```python\\n")
    put back in front when the piece starts inside a code block, so the unsent rest from a piece
    is reopen + text[start:]. A piece ends after the last newline, else the last space, in the
    second half of its window, and never between two backticks. A code block cut in two is closed
    at the end of its piece and reopened, with its language, at the start of the next.
    Code blocks are tracked by fence lines: ``` at the start of a line in `text`, so ``` inside
    a line never counts, wherever a piece happens to begin.
    Pieces of only spaces and newlines are dropped.
    """
    pieces, start, fence = [], 0, None  # fence: "```lang" of the code block we are in
    while start < len(text):
        reopen = fence + "\n" if fence else ""
        room = limit - utf16(reopen) - 4  # 4 for the "\n```" that may close the piece
        end, units = start, 0
        while end < len(text):
            units += 2 if ord(text[end]) > 0xFFFF else 1
            if units > room:
                break
            end += 1
        end = max(end, start + 1)  # always move on, however long the fence line is
        if end < len(text):
            for sep in ("\n", " "):
                cut = text.rfind(sep, (start + end) // 2, end)
                if cut >= 0:
                    end = cut + 1
                    break
            else:
                while end > start + 1 and text[end - 1] == "`" == text[end]:
                    end -= 1
        body = text[start:end]
        line_starts = [i + 1 for i in range(start, end - 1) if text[i] == "\n"]
        if start == 0 or text[start - 1] == "\n":
            line_starts.insert(0, start)
        for at in line_starts:
            line_end = text.find("\n", at)
            line = text[at:] if line_end < 0 else text[at:line_end]
            found = FENCE.match(line)
            if found and line.count("```") == 1:  # "```x```" opens and closes on one line
                fence = None if fence else "```" + found.group(1)
        if body.strip():
            piece = reopen + body
            if fence and end < len(text):
                piece += ("" if body.endswith("\n") else "\n") + "```"
            pieces.append((start, reopen, piece))
        start = end
    return pieces


def send_text(make_request, text):
    """Send text piece by piece; make_request(index, piece) builds each request.

    On a failure the rest is not sent, and the result carries "unsent": the text from the failed
    piece on (with its code fence reopened), the only part that may be sent again.
    """
    pieces = split_text(text, LIMIT)
    done = 0
    for i, (_, _, piece) in enumerate(pieces):
        status, payload = send(lambda: make_request(i, piece))
        if not ok(status):
            break
        done += 1
    progress = {"sent": done, "chunks": len(pieces)}
    if done < len(pieces):
        start, reopen, _ = pieces[done]
        progress["unsent"] = reopen + text[start:]
    return status, payload, progress


def outbox_file(path):
    """The real path of a file inside OUTBOX (a relative path is taken inside it), or None.

    Uploads only come from OUTBOX, so a chat message cannot talk the bot into sending other VM files.
    """
    base, expanded = os.path.realpath(OUTBOX), os.path.expanduser(path)
    real = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(base, expanded))
    try:
        inside = os.path.commonpath([real, base]) == base
    except ValueError:  # different drives on Windows: certainly not inside
        return None
    return real if inside and os.path.isfile(real) else None


def read_text():
    if sys.stdin is None or sys.stdin.isatty():  # None when started with no stdin at all
        return ""
    return sys.stdin.read().rstrip("\n")


def usage(problem):
    print(problem + "\n" + __doc__, file=sys.stderr)
    return 2


def ids(*values):
    """Discord ids (snowflakes) are ASCII digits only."""
    return all(DIGITS.fullmatch(v) for v in values)


def main(argv):
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    progress = None
    if cmd in ("reply", "followup", "send", "dm"):
        text = read_text()
        if not text.strip():
            return usage("send the text on stdin")
    if cmd == "info" and not args:
        status, payload = send(lambda: request("GET", API + "/users/@me"))
    elif cmd in ("reply", "followup") and len(args) in (2, 3) and ids(args[0]) and args[1] \
            and (len(args) == 2 or args[2] == "ephemeral"):
        base = f"{API}/webhooks/{args[0]}/{urllib.parse.quote(args[1], safe='')}"

        def make(i, piece):
            body = {"content": piece, "allowed_mentions": NO_PINGS}
            if i == 0 and cmd == "reply":  # the deferred "thinking..." answer becomes the first piece
                return request("PATCH", base + "/messages/@original", body, token=False)
            if len(args) == 3:  # follow-ups are public unless flagged, even after an ephemeral answer
                body["flags"] = 64
            return request("POST", base, body, token=False)
        status, payload, progress = send_text(make, text)
        if cmd == "reply":  # false: "thinking..." is still showing, so the rest goes out with reply again
            progress["original_edited"] = progress["sent"] > 0
    elif cmd == "send" and len(args) == 1 and ids(args[0]):
        status, payload, progress = send_text(
            lambda i, piece: request("POST", f"{API}/channels/{args[0]}/messages",
                                     {"content": piece, "allowed_mentions": NO_PINGS}), text)
    elif cmd == "dm" and len(args) == 1 and ids(args[0]):
        status, payload = send(lambda: request("POST", API + "/users/@me/channels", {"recipient_id": args[0]}))
        if ok(status) and isinstance(payload, dict) and payload.get("id"):
            channel = payload["id"]
            status, payload, progress = send_text(
                lambda i, piece: request("POST", f"{API}/channels/{channel}/messages",
                                         {"content": piece, "allowed_mentions": NO_PINGS}), text)
        elif ok(status):  # an answer without a channel id: nothing was sent, so do not report success
            status, payload = None, {"error": "no DM channel id in Discord's answer", "not_sent": True}
    elif cmd == "upload" and len(args) == 2 and ids(args[0]):
        path = outbox_file(args[1])
        if path is None:
            return usage("upload sends only files inside " + OUTBOX)
        body = {"content": "", "allowed_mentions": NO_PINGS,
                "attachments": [{"id": 0, "filename": safe_name(path)}]}
        status, payload = send(lambda: request("POST", f"{API}/channels/{args[0]}/messages", body, upload=path))
    elif cmd == "typing" and len(args) == 1 and ids(args[0]):
        status, payload = send(lambda: request("POST", f"{API}/channels/{args[0]}/typing"))
    elif cmd == "profile" and len(args) == 1 and ids(args[0]):
        status, payload = send(lambda: request("GET", f"{API}/users/{args[0]}"))
    elif cmd == "register" and len(args) in (1, 2) and ids(*args):
        # A guild command works at once in that one server; a global one can take a while to show up.
        where = f"/applications/{args[0]}" + (f"/guilds/{args[1]}" if len(args) == 2 else "") + "/commands"
        status, payload = send(lambda: request("PUT", API + where, [MUSE_COMMAND]))
    else:
        # The arguments are not echoed: an interactionToken among them would end up in logs.
        return usage(f"unknown command or wrong arguments: {cmd} ({len(args)} arguments)")
    result = {"status": status, "response": payload}
    if progress is not None:
        result.update(progress)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if ok(status) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
