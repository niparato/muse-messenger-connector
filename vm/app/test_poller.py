#!/usr/bin/env python3
"""Local test for poller.py against a stub Worker HTTP server.

The stub mimics the Cloudflare Worker relay: GET /pending returns two
events, POST /ack records the acked keys and clears them. Checks:
  1. poller with no worker_url configured -> message + exit 0
  2. poller run 1 -> both events stored in a temp queue.db, both keys acked
  3. stub re-serves the same events (same messageIds) -> poller run 2
     stores nothing new (dedupe by messageId) and acks again
  4. event from a user outside allowed_user_ids -> dropped, still acked
  5. new-shape sticker event (message object with keywords, plus
     markAsReadToken and replyToken) -> new fields land on the stored row,
     verified through queue_tool.py pending-json
Exits non-zero if any check fails.
"""
import json
import unittest
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
TOKEN = "test-fetch-token"
USER = "U_test_user_0001"
STRANGER = "U_stranger_9999"

state = {"events": [], "acked": []}

EVENTS = [
    {"key": "m_200001", "event": {"userId": USER, "text": "1通目", "timestamp": 1730000000000, "messageId": "200001"}},
    {"key": "m_200002", "event": {"userId": USER, "text": "2通目", "timestamp": 1730000001000, "messageId": "200002"}},
]


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self):
        return self.headers.get("Authorization") == "Bearer " + TOKEN

    def do_GET(self):
        if self.path == "/pending?sources=line":
            if not self._auth_ok():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, state["events"])
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path == "/ack":
            if not self._auth_ok():
                self._json(401, {"error": "unauthorized"})
                return
            keys = json.loads(raw.decode("utf-8")).get("keys", [])
            state["acked"].extend(keys)
            state["events"] = [e for e in state["events"] if e["key"] not in keys]
            self._json(200, {"status": "ok", "deleted": len(keys)})
        else:
            self._json(404, {"error": "not found"})


results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS" if ok else "FAIL") + "  " + name + ("  " + detail if detail else ""))


def run_poller(cfg_path, data_dir):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["MESSENGER_CONFIG"] = cfg_path
    env["MESSENGER_DATA_DIR"] = data_dir
    return subprocess.run(
        [sys.executable, os.path.join(BASE, "poller.py")],
        capture_output=True, text=True, env=env, timeout=60,
    )


def run_queue_tool(data_dir, *cli_args):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["MESSENGER_DATA_DIR"] = data_dir
    return subprocess.run(
        [sys.executable, os.path.join(BASE, "queue_tool.py"), *cli_args],
        capture_output=True, text=True, encoding='utf-8', env=env, timeout=60,
    )


def queue_rows(data_dir):
    sys.path.insert(0, BASE)
    os.environ["MESSENGER_DATA_DIR"] = data_dir
    import importlib
    import store
    importlib.reload(store)
    return store.list_events(only_pending=False, limit=100)


def main():
    tmp_context = tempfile.TemporaryDirectory(prefix="poller-test-", dir=BASE)
    tmp = tmp_context.name
    data_dir = os.path.join(tmp, "data")

    # 1. not configured
    cfg0 = os.path.join(tmp, "config-empty.json")
    with open(cfg0, "w", encoding="utf-8") as f:
        json.dump({}, f)
    r = run_poller(cfg0, data_dir)
    check("unconfigured poller exits 0 with a notice",
          r.returncode == 0 and "not configured" in r.stdout, r.stdout.strip())

    # stub server
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = os.path.join(tmp, "config.json")
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump({
            "worker_url": "http://127.0.0.1:%d" % port,
            "fetch_token": TOKEN,
            "sources": {"line": {"type": "line", "owner_id": USER, "allowed_ids": []}},
        }, f)

    for item in EVENTS:
        item.update(source='line', type='line')
    # 2. first run
    state["events"] = list(EVENTS)
    r = run_poller(cfg, data_dir)
    rows = queue_rows(data_dir)
    check("run 1 stores both events",
          r.returncode == 0 and len(rows) == 2 and "stored=2" in r.stdout,
          r.stdout.strip())
    check("run 1 acks both keys and stub is drained",
          sorted(state["acked"]) == ["m_200001", "m_200002"] and state["events"] == [],
          "acked=%s" % state["acked"])

    # 3. same events again -> dedupe
    state["events"] = list(EVENTS)
    state["acked"] = []
    r = run_poller(cfg, data_dir)
    rows = queue_rows(data_dir)
    check("run 2 dedupes by messageId (still 2 rows) and acks again",
          r.returncode == 0 and len(rows) == 2 and "duplicates=2" in r.stdout
          and sorted(state["acked"]) == ["m_200001", "m_200002"],
          r.stdout.strip())

    # 4. stranger event -> dropped but acked
    state["events"] = [
        {"key": "m_200003", "event": {"userId": STRANGER, "text": "部外者", "timestamp": 1730000002000, "messageId": "200003"}}
    ]
    state["events"][0].update(source='line', type='line')
    state["acked"] = []
    r = run_poller(cfg, data_dir)
    rows = queue_rows(data_dir)
    check("stranger event dropped (not stored) and acked",
          r.returncode == 0 and len(rows) == 2 and "waiting=1" in r.stdout
          and state["acked"] == ["m_200003"],
          r.stdout.strip())

    # 5. new-shape sticker event -> new fields stored, visible in pending-json
    sticker_event = {
        "key": "m_200004",
        "event": {
            "userId": USER,
            "text": "[スタンプ] ありがとう",
            "timestamp": 1730000003000,
            "messageId": "200004",
            "type": "message",
            "message": {
                "type": "sticker",
                "id": "200004",
                "packageId": "446",
                "stickerId": "1988",
                "keywords": ["ありがとう", "感謝"],
            },
            "markAsReadToken": "test-mark-token",
            "replyToken": "test-reply-token",
        },
    }
    sticker_event.update(source='line', type='line')
    state["events"] = [sticker_event]
    state["acked"] = []
    r = run_poller(cfg, data_dir)
    check("run 5 stores the sticker event and acks it",
          r.returncode == 0 and "stored=1" in r.stdout
          and state["acked"] == ["m_200004"],
          r.stdout.strip())
    rj = run_queue_tool(data_dir, "pending-json")
    try:
        pending = json.loads(rj.stdout)
    except ValueError:
        pending = []
    srow = next((x for x in pending if x.get("id") is not None
                 and x.get("event", {}).get("message", {}).get("id") == "200004"),
                None)
    check("pending-json exposes the new fields for the sticker row",
          srow is not None
          and srow["event"]["message"]["type"] == "sticker"
          and srow["event"]["message"]["keywords"] == ["ありがとう", "感謝"]
          and srow["event"]["message"]["packageId"] == "446"
          and srow["event"]["markAsReadToken"] == "test-mark-token"
          and srow["event"]["replyToken"] == "test-reply-token"
          and srow["text"] == "[スタンプ] ありがとう"
          and srow["event"]["userId"] == USER,
          rj.stdout.strip()[:200])

    server.shutdown()
    server.server_close()
    tmp_context.cleanup()
    failed = results.count(False)
    print("\n%d/%d passed" % (len(results) - failed, len(results)))
    return 1 if failed else 0


class RegressionTest(unittest.TestCase):
    def test_telegram_nested_replies_and_sender_chat(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'tg': {'type': 'telegram', 'owner_id': '1', 'allowed_ids': ['2']}}}
        event = {'fromId': 1, 'message': {'from': {'id': 1}, 'reply_to_message': {'message_id': 4, 'from': {'id': 2}, 'reply_to_message': {'message_id': 3, 'from': {'id': 9}, 'text': 'secret'}, 'quote': {'text': 'secret'}}, 'external_reply': {'message_id': 8, 'text': 'secret'}, 'forward_origin': {'secret': 'forwarded'}}}
        items = [{'key': 'a', 'source': 'tg', 'type': 'telegram', 'event': event}, {'key': 'b', 'source': 'tg', 'type': 'telegram', 'event': {'fromId': 1, 'message': {'sender_chat': {'id': 10}}}}]
        with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', side_effect=[items, {}]), patch.object(poller.store, 'enqueue', return_value=(1, True)) as enqueue, patch.object(poller.store, 'record_waiting') as waiting:
            self.assertEqual(poller.main(), 0)
            self.assertEqual(enqueue.call_count, 1)
            message = enqueue.call_args.args[5]['message']
            self.assertEqual(message['reply_to_message']['reply_to_message'], {'message_id': 3})
            self.assertNotIn('quote', message['reply_to_message'])
            self.assertEqual(message['external_reply'], {'message_id': 8})
            self.assertEqual(message['forward_origin'], {'secret': 'forwarded'})
            waiting.assert_called_once_with('tg', '')

    def test_telegram_reply_to_this_bot(self):
        from unittest.mock import patch
        import poller
        def quoted(chat_type):
            message = {'chat': {'type': chat_type}, 'quote': {'text': 'q'}, 'reply_to_message': {'message_id': 5, 'from': {'id': 77, 'is_bot': True}, 'text': 'answer'}}
            cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'tg': {'type': 'telegram', 'owner_id': '1'}}}
            items = [{'key': 'a', 'source': 'tg', 'type': 'telegram', 'event': {'fromId': 1, 'message': message}}]
            with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', side_effect=[items, {}]), patch.object(poller.store, 'enqueue', return_value=(1, True)):
                self.assertEqual(poller.main(), 0)
            return message
        private, group = quoted('private'), quoted('supergroup')
        self.assertEqual((private['quote'], private['reply_to_message']['text']), ({'text': 'q'}, 'answer'))
        self.assertEqual((group.get('quote'), group['reply_to_message']), (None, {'message_id': 5}))

    def test_mismatch_retries_without_ack(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'bad': {'type': 'line'}, 'good': {'type': 'line', 'owner_id': '42'}}}
        bad = {'key': 'bad-key', 'source': 'bad', 'type': 'telegram', 'event': {}}
        good = {'key': 'good-key', 'source': 'good', 'type': 'line', 'event': {'userId': '42'}}
        with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', side_effect=[[bad], [good], {}]) as request, patch.object(poller.store, 'enqueue', return_value=(1, True)):
            self.assertEqual(poller.main(), 0)
            self.assertIn('sources=good', request.call_args_list[1].args[0])
            self.assertEqual(request.call_args_list[2].kwargs['body'], {'keys': ['good-key']})

    def test_reloaded_permission_is_used(self):
        from unittest.mock import patch
        import poller
        initial = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line', 'owner_id': '42'}}}
        changed = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line', 'owner_id': 'other'}}}
        items = [{'key': 'a', 'source': 'line', 'type': 'line', 'event': {'userId': '42'}}]
        with patch.object(poller, 'load_config', side_effect=[initial, changed]), patch.object(poller, 'request_json', side_effect=[items, {}]), patch.object(poller.store, 'enqueue') as enqueue, patch.object(poller.store, 'record_waiting') as waiting:
            self.assertEqual(poller.main(), 0)
            enqueue.assert_not_called()
            waiting.assert_called_once_with('line', '42')

    def test_unrequested_and_keyless_are_not_acked_or_retried(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line'}}}
        items = [{'source': 'line', 'type': 'line'}, {'key': 'x', 'source': 'other', 'type': 'line'}]
        with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', return_value=items) as request:
            self.assertEqual(poller.main(), 0)
            self.assertEqual(request.call_count, 1)

    def test_reload_failure_does_not_ack(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line'}}}
        with patch.object(poller, 'load_config', side_effect=[cfg, ValueError()]), patch.object(poller, 'request_json', return_value=[{'key': 'x', 'source': 'line', 'type': 'line'}]) as request:
            self.assertEqual(poller.main(), 1)
            self.assertEqual(request.call_count, 1)

    def test_allowed_without_owner_and_empty_sender_denied(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line', 'owner_id': '', 'allowed_ids': ['42', '']}}}
        items = [{'key': 'a', 'source': 'line', 'type': 'line', 'event': {'userId': '42'}}, {'key': 'b', 'source': 'line', 'type': 'line', 'event': {}}]
        with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', side_effect=[items, {}]), patch.object(poller.store, 'enqueue', return_value=(1, True)) as enqueue, patch.object(poller.store, 'record_waiting') as waiting:
            self.assertEqual(poller.main(), 0)
            self.assertEqual(enqueue.call_count, 1)
            waiting.assert_called_once_with('line', '')

    def test_store_failure_returns_one(self):
        from unittest.mock import patch
        import poller
        cfg = {'worker_url': 'http://example', 'fetch_token': 'token', 'sources': {'line': {'type': 'line', 'owner_id': '42'}}}
        items = [{'key': 'a', 'source': 'line', 'type': 'line', 'event': {'userId': '42'}}]
        with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', return_value=items), patch.object(poller.store, 'enqueue', side_effect=OSError):
            self.assertEqual(poller.main(), 1)


class PollerTest(unittest.TestCase):
    def test_existing_cases(self):
        self.assertEqual(main(), 0)

if __name__ == "__main__":
    raise SystemExit(main())
