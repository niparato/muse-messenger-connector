#!/usr/bin/env python3
"""Telegram helper for the custom.telegram-bot connector: the basic things a chat bot does.

The bot token is never read directly. The credential is registered with the placement
url_path_segment:/bot{}; the helper puts Muse's raw hsurr: surrogate into the URL path
and Muse swaps in the real token only on approved requests to api.telegram.org.
The surrogate goes in raw: the bundled url_with_surrogate_path_segment percent-encodes
its colon, and then the swap does not match (Telegram answers 404 even for a valid token).
Request URLs carry the surrogate, so they are never printed.

<chat> is a chat id, or <chatId>/<threadId> for a topic in a forum group.

Usage:
  telegram_bot.py info                                     -> getMe (connection check)
  telegram_bot.py send <chat> [<replyToMessageId>] < text  -> sendMessage, in pieces of 4096 UTF-16 units
  telegram_bot.py photo <chat> <url|fileId> [<replyToMessageId>]    -> sendPhoto
  telegram_bot.py document <chat> <url|fileId> [<replyToMessageId>] -> sendDocument
  telegram_bot.py sticker <chat> <fileId|url> [<replyToMessageId>]  -> sendSticker
  telegram_bot.py upload <chat> <path> [<replyToMessageId>] -> sendPhoto or sendDocument, file in ~/workspace/outbox
  telegram_bot.py typing <chat>                            -> sendChatAction typing
  telegram_bot.py react <chat> <messageId> [<emoji>]       -> setMessageReaction (default 👀)
  telegram_bot.py profile <chat>                           -> getChat
  telegram_bot.py file <fileId> <name|path>                -> getFile, then download into ~/workspace/received
  telegram_bot.py webhook-set <url> <secretFile>           -> setWebhook (secret_token read from the file)
  telegram_bot.py webhook-info                             -> getWebhookInfo
  telegram_bot.py webhook-delete                           -> deleteWebhook (when stopping)
"""
import http.client
import json
import mimetypes
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import dynamic_credential_entry, ensure_allowed_url

CREDENTIAL = "custom.telegram-bot"
HOSTS = ["api.telegram.org"]
LIMIT = 4096  # message text limit; Telegram counts UTF-16 units, so emoji count twice
OUTBOX = os.path.expanduser("~/workspace/outbox")
RECEIVED = os.path.expanduser("~/workspace/received")
PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
PHOTO_MAX = 10 * 1024 * 1024  # sendPhoto takes up to 10 MB; bigger images go out as documents
MAX_WAIT = 30  # the longest 429 retry_after the helper waits out by itself
DIGITS = re.compile(r"[0-9]+")  # str.isdigit() would also pass "²" and full-width digits


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def url(path):
    """https://api.telegram.org/<path>, with the raw surrogate in place of {}."""
    entry = dynamic_credential_entry(CREDENTIAL)
    if not isinstance(entry, dict) or not entry.get("surrogate"):
        raise RuntimeError(CREDENTIAL + " is not connected")
    full = "https://api.telegram.org/" + path.replace("{}", str(entry["surrogate"]).strip(), 1)
    ensure_allowed_url(full, HOSTS)
    return full


def multipart(fields, name, path):
    """multipart/form-data body with the text fields and one local file."""
    boundary = uuid.uuid4().hex
    filename = os.path.basename(path).replace('"', "_").replace("\r", "_").replace("\n", "_")
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]
    with open(path, "rb") as f:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f"Content-Type: {ctype}\r\n\r\n".encode() + f.read() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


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
    return {"saved_to": path, "bytes": size}


def send(make, save_to=None, attempts=3):
    """Build the request with make() and open it; returns (status, payload).

    status None means no answer came back, so a message may or may not have arrived;
    payload["not_sent"] is True when it stopped before the request left (credential, local file).
    A 429 is waited out and retried while Telegram asks for at most MAX_WAIT seconds.
    """
    for attempt in range(attempts):
        try:
            request = make()
        except (OSError, RuntimeError) as e:
            return None, {"error": f"{type(e).__name__}: {e}", "not_sent": True}
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
                if save_to is None or response.status != 200:
                    return response.status, parse(response.read())
                return response.status, save(response, save_to)
        except urllib.error.HTTPError as e:
            payload = parse(read_quietly(e))
            wait = (payload.get("parameters") or {}).get("retry_after") if isinstance(payload, dict) else None
            if e.code != 429 or not isinstance(wait, (int, float)) or wait > MAX_WAIT or attempt == attempts - 1:
                return e.code, payload
            time.sleep(wait)
        except (OSError, RuntimeError, http.client.HTTPException) as e:
            # Timeout, network, refused redirect or a failed save: no full answer came back.
            return None, {"error": f"{type(e).__name__}: {e}"}


def call(method, params, upload=None):
    """POST one Bot API method; upload=(field, path) sends a local file as multipart."""
    def make():
        if upload:
            fields = {k: v if isinstance(v, str) else json.dumps(v) for k, v in params.items()}
            body, ctype = multipart(fields, *upload)
        else:
            body, ctype = json.dumps(params).encode("utf-8"), "application/json"
        return urllib.request.Request(url("bot{}/" + method), data=body,
                                      headers={"Content-Type": ctype}, method="POST")
    return send(make)


def split_text(text, limit):
    """(start, piece) pairs of at most `limit` UTF-16 units; start is where the piece begins in text.

    A piece ends after the last newline, else the last space, in the second half of its window,
    so words and lines stay whole. Pieces of only spaces and newlines are dropped.
    """
    pieces, start = [], 0
    while start < len(text):
        end, units = start, 0
        while end < len(text):
            units += 2 if ord(text[end]) > 0xFFFF else 1
            if units > limit:
                break
            end += 1
        if end < len(text):
            for sep in ("\n", " "):
                cut = text.rfind(sep, (start + end) // 2, end)
                if cut >= 0:
                    end = cut + 1
                    break
        if text[start:end].strip():
            pieces.append((start, text[start:end]))
        start = end
    return pieces


def chat_target(value):
    """'<chatId>' or '<chatId>/<threadId>' -> the params that address it, or None when malformed."""
    chat_id, slash, thread = value.partition("/")
    if not chat_id or (slash and not DIGITS.fullmatch(thread)):
        return None
    return {"chat_id": chat_id, "message_thread_id": int(thread)} if slash else {"chat_id": chat_id}


def reply_to(params, message_id):
    if message_id is not None:
        # allow_sending_without_reply: still send if the original message was deleted.
        params["reply_parameters"] = {"message_id": int(message_id), "allow_sending_without_reply": True}
    return params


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


def read_text():
    if sys.stdin is None or sys.stdin.isatty():  # None when started with no stdin at all
        return ""
    return sys.stdin.read().rstrip("\n")


def usage(problem):
    print(problem + "\n" + __doc__, file=sys.stderr)
    return 2


def main(argv):
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    progress = None
    sends = {"send": 1, "photo": 2, "document": 2, "sticker": 2, "upload": 2}  # command -> arguments before the reply id
    if cmd in sends and len(args) in (sends[cmd], sends[cmd] + 1):
        target = chat_target(args[0])
        reply = args[sends[cmd]] if len(args) > sends[cmd] else None
        if target is None or (reply is not None and not DIGITS.fullmatch(reply)):
            return usage("bad chat or replyToMessageId: " + " ".join(args))
    elif cmd in ("typing", "react", "profile") and args:
        target = chat_target(args[0])
        if target is None:
            return usage("bad chat: " + args[0])
    if cmd == "info" and not args:
        status, payload = call("getMe", {})
    elif cmd == "send" and len(args) in (1, 2):
        text = read_text()
        if not text.strip():
            return usage("send the text on stdin")
        pieces = split_text(text, LIMIT)
        done = 0
        for _, piece in pieces:
            # Only the first piece is shown as a reply to the user's message.
            params = reply_to(dict(target, text=piece), reply if done == 0 else None)
            status, payload = call("sendMessage", params)
            if status != 200:
                break
            done += 1
        progress = {"sent": done, "chunks": len(pieces)}
        if done < len(pieces):
            progress["unsent"] = text[pieces[done][0]:]
    elif cmd in ("photo", "document", "sticker") and len(args) in (2, 3):
        method = {"photo": "sendPhoto", "document": "sendDocument", "sticker": "sendSticker"}[cmd]
        status, payload = call(method, reply_to(dict(target, **{cmd: args[1]}), reply))
    elif cmd == "upload" and len(args) in (2, 3):
        path = outbox_file(args[1])
        if path is None:
            return usage("upload sends only files inside " + OUTBOX)
        params = reply_to(dict(target), reply)
        status = 400  # stands for "send it as a document" unless it goes out as a photo
        if os.path.splitext(path)[1].lower() in PHOTO_TYPES and os.path.getsize(path) <= PHOTO_MAX:
            status, payload = call("sendPhoto", params, upload=("photo", path))
        # Not an image, too big, or refused as a photo (e.g. its shape): send it as a file.
        # Only on 400: after a timeout (None) the photo may already be there.
        if status == 400:
            status, payload = call("sendDocument", params, upload=("document", path))
    elif cmd == "typing" and len(args) == 1:
        status, payload = call("sendChatAction", dict(target, action="typing"))
    elif cmd == "react" and len(args) in (2, 3) and DIGITS.fullmatch(args[1]):
        emoji = args[2] if len(args) == 3 else "👀"
        status, payload = call("setMessageReaction", {"chat_id": target["chat_id"], "message_id": int(args[1]),
                                                      "reaction": [{"type": "emoji", "emoji": emoji}]})
    elif cmd == "profile" and len(args) == 1:
        status, payload = call("getChat", {"chat_id": target["chat_id"]})
    elif cmd == "file" and len(args) == 2:
        save_to = received_path(args[1])
        if save_to is None:
            return usage("files are saved only inside " + RECEIVED)
        status, payload = call("getFile", {"file_id": args[0]})
        result = payload.get("result") if status == 200 and isinstance(payload, dict) else None
        if isinstance(result, dict) and result.get("file_path"):
            path = urllib.parse.quote(result["file_path"], safe="/")
            status, payload = send(lambda: urllib.request.Request(url("file/bot{}/" + path)), save_to=save_to)
            payload = {"ok": status == 200, "result": payload}
        elif status == 200:  # file_path is optional in the Bot API: nothing to download
            payload = {"ok": False, "description": "Telegram gave no file_path for this file", "result": result}
    elif cmd == "webhook-set" and len(args) == 2:
        try:
            with open(args[1], encoding="utf-8") as f:
                secret = f.readline().strip()
        except OSError as e:
            return usage(f"cannot read the secret file: {type(e).__name__}")
        if not secret:
            return usage("the secret file is empty")
        status, payload = call("setWebhook", {"url": args[0], "secret_token": secret,
                                              "allowed_updates": ["message", "edited_message"]})
    elif cmd == "webhook-info" and not args:
        status, payload = call("getWebhookInfo", {})
    elif cmd == "webhook-delete" and not args:
        status, payload = call("deleteWebhook", {"drop_pending_updates": False})
    else:
        return usage(f"unknown command or wrong arguments: {cmd} ({len(args)} arguments)")
    result = {"status": status, "response": payload}
    if progress is not None:
        result.update(progress)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if status == 200 and isinstance(payload, dict) and payload.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
