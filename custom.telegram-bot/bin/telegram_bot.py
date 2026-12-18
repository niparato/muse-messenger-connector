#!/usr/bin/env python3
"""Telegram helper for the custom.telegram-bot connector: the basic things a chat bot does.

The bot token is never read directly. The credential is registered with the placement
url_path_segment:/bot{}; the helper puts Muse's raw hsurr: surrogate into the URL path
and Muse swaps in the real token only on approved requests to api.telegram.org.
The surrogate goes in raw: the bundled url_with_surrogate_path_segment percent-encodes
its colon, and then the swap does not match (Telegram answers 404 even for a valid token).
Request URLs carry the surrogate, so they are never printed.

Usage:
  telegram_bot.py info                                       -> getMe (connection check)
  telegram_bot.py send <chatId> [<replyToMessageId>] < text  -> sendMessage, split every 4000 chars
  telegram_bot.py photo <chatId> <path|url|fileId> [<replyToMessageId>]    -> sendPhoto
  telegram_bot.py document <chatId> <path|url|fileId> [<replyToMessageId>] -> sendDocument
  telegram_bot.py sticker <chatId> <fileId|url> [<replyToMessageId>]       -> sendSticker
  telegram_bot.py typing <chatId>                            -> sendChatAction typing
  telegram_bot.py react <chatId> <messageId> [<emoji>]       -> setMessageReaction (default 👀)
  telegram_bot.py profile <chatId>                           -> getChat
  telegram_bot.py file <fileId> <outputPath>                 -> getFile, then download the file
  telegram_bot.py webhook-set <url> <secretFile>             -> setWebhook (secret_token read from the file)
  telegram_bot.py webhook-info                               -> getWebhookInfo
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
from dynamic_credentials import dynamic_credential_entry, ensure_allowed_url, read_json_response

CREDENTIAL = "custom.telegram-bot"
HOSTS = ["api.telegram.org"]
CHUNK = 4000  # Telegram allows 4096; the margin covers characters it counts twice


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def url(path):
    """https://api.telegram.org/<path>, with the raw surrogate in place of {}."""
    surrogate = str(dynamic_credential_entry(CREDENTIAL)["surrogate"]).strip()
    full = "https://api.telegram.org/" + path.replace("{}", surrogate, 1)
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


def send(request, save_to=None):
    """Open the request and return (status, payload); status None means no answer came back."""
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
            if save_to is None:
                return response.status, read_json_response(response)
            with open(save_to, "wb") as f:
                shutil.copyfileobj(response, f)
                return response.status, {"saved_to": save_to, "bytes": f.tell()}
    except urllib.error.HTTPError as e:
        try:
            payload = read_json_response(e)
        except Exception:
            # The body only adds detail to the report; the status code already says it failed.
            payload = {}
        return e.code, payload
    except (OSError, RuntimeError) as e:
        # Timeout, network or credential-helper failure: the request may or may not have arrived.
        return None, {"error": f"{type(e).__name__}: {e}"}


def call(method, params, upload=None):
    """POST one Bot API method; upload=(field, path) sends a local file as multipart."""
    if upload:
        fields = {k: v if isinstance(v, str) else json.dumps(v) for k, v in params.items()}
        body, ctype = multipart(fields, *upload)
    else:
        body, ctype = json.dumps(params).encode("utf-8"), "application/json"
    request = urllib.request.Request(url("bot{}/" + method), data=body,
                                     headers={"Content-Type": ctype}, method="POST")
    return send(request)


def reply_to(params, message_id):
    if message_id is not None:
        # allow_sending_without_reply: still send if the original message was deleted.
        params["reply_parameters"] = {"message_id": int(message_id), "allow_sending_without_reply": True}
    return params


def read_text():
    if sys.stdin is None or sys.stdin.isatty():  # None when started with no stdin at all
        return ""
    return sys.stdin.read().rstrip("\n")


def usage(problem):
    print(problem + "\n" + __doc__, file=sys.stderr)
    return 2


def reply_arg(args, index):
    """The optional reply target at args[index]: None if absent, False if it is not a message id."""
    if len(args) <= index:
        return None
    return args[index] if args[index].isdigit() else False


def main(argv):
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    progress = None
    index = {"send": 1, "photo": 2, "document": 2, "sticker": 2}.get(cmd)
    reply = reply_arg(args, index) if index else None
    if reply is False:
        return usage("replyToMessageId must be a number")
    if cmd == "info" and not args:
        status, payload = call("getMe", {})
    elif cmd == "send" and len(args) in (1, 2):
        text = read_text()
        if not text:
            return usage("send the text on stdin")
        chunks = [text[i:i + CHUNK] for i in range(0, len(text), CHUNK)]
        done = 0
        for chunk in chunks:
            # Only the first piece is shown as a reply to the user's message.
            params = reply_to({"chat_id": args[0], "text": chunk}, reply if done == 0 else None)
            status, payload = call("sendMessage", params)
            if status != 200:
                break
            done += 1
        progress = {"sent": done, "chunks": len(chunks)}
    elif cmd in ("photo", "document", "sticker") and len(args) in (2, 3):
        method = {"photo": "sendPhoto", "document": "sendDocument", "sticker": "sendSticker"}[cmd]
        params = reply_to({"chat_id": args[0]}, reply)
        if cmd != "sticker" and os.path.isfile(args[1]):
            status, payload = call(method, params, upload=(cmd, args[1]))
        else:  # an https URL or a Telegram file_id
            params[cmd] = args[1]
            status, payload = call(method, params)
    elif cmd == "typing" and len(args) == 1:
        status, payload = call("sendChatAction", {"chat_id": args[0], "action": "typing"})
    elif cmd == "react" and len(args) in (2, 3) and args[1].isdigit():
        emoji = args[2] if len(args) == 3 else "👀"
        status, payload = call("setMessageReaction", {"chat_id": args[0], "message_id": int(args[1]),
                                                      "reaction": [{"type": "emoji", "emoji": emoji}]})
    elif cmd == "profile" and len(args) == 1:
        status, payload = call("getChat", {"chat_id": args[0]})
    elif cmd == "file" and len(args) == 2:
        status, payload = call("getFile", {"file_id": args[0]})
        if status == 200 and payload.get("ok"):
            path = urllib.parse.quote(payload["result"]["file_path"], safe="/")
            status, payload = send(urllib.request.Request(url("file/bot{}/" + path)), save_to=args[1])
            payload = {"ok": status == 200, "result": payload}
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
    else:
        return usage("unknown command or wrong arguments: " + " ".join(argv[1:]))
    result = {"status": status, "response": payload}
    if progress is not None:
        result.update(progress)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if status == 200 and payload.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
