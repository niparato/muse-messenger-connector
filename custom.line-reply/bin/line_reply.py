#!/usr/bin/env python3
"""Reply-only LINE helper for the custom.line-reply connector.

It answers messages that came in to the LINE Official Account, and nothing else.
The channel access token is never read directly: dynamic_credentials places a
surrogate on the request and Muse swaps in the real credential only for
requests to the registered host, api.line.me.

Usage:
  line_reply.py reply <replyToken> <text> -> POST /v2/bot/message/reply
  line_reply.py push <userId> <text>      -> POST /v2/bot/message/push
      push is only for the sender of a message that came in,
      when reply said "Invalid reply token" (the token lasts about a minute).
"""
import json
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

BASE = "https://api.line.me"
PROVIDER = "custom.line-reply"
HOSTS = ["api.line.me"]
# command -> (path, key that names who gets the text)
COMMANDS = {
    "reply": ("/v2/bot/message/reply", "replyToken"),
    "push": ("/v2/bot/message/push", "to"),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(path, body):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    add_surrogate_to_request(request, PROVIDER, allowed_hosts=HOSTS)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=60) as response:
            return response.status, read_json_response(response)
    except urllib.error.HTTPError as e:
        try:
            payload = read_json_response(e)
        except Exception:
            # The body only adds detail to the report; the status code already says it failed.
            payload = {}
        return e.code, payload


def main(argv):
    if len(argv) != 4 or argv[1] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    path, key = COMMANDS[argv[1]]
    status, payload = call(path, {key: argv[2], "messages": [{"type": "text", "text": argv[3]}]})
    print(json.dumps({"status": status, "response": payload}, ensure_ascii=False))
    return 0 if 200 <= status < 300 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
