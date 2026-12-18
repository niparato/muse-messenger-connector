"""Test the messenger queue, the hook check and the poller with unittest."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import store
import poller
import hook_check
import queue_tool
ROOT = os.path.dirname(os.path.abspath(__file__))

class Stub(BaseHTTPRequestHandler):
    calls = []
    items = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.respond(self.items)

    def do_POST(self):
        self.handle_body()

    def do_PATCH(self):
        self.handle_body()

    def handle_body(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.calls.append((self.command, self.path, body))
        self.respond({'ok': True, 'result': {'id': 1}})

    def respond(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

class InboundTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {'MESSENGER_DATA_DIR': self.tmp.name, 'MESSENGER_CONFIG': os.path.join(self.tmp.name, 'config.json'), 'MESSENGER_SECRETS_DIR': self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        Stub.calls = []
        Stub.items = []
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Stub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = 'http://127.0.0.1:%s' % self.server.server_address[1]
        os.environ['MESSENGER_DISCORD_API_BASE'] = self.base

    def config(self, obj):
        with open(os.environ['MESSENGER_CONFIG'], 'w', encoding='utf-8') as f:
            json.dump(obj, f)

    def cli(self, func, args):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['tool'] + args), contextlib.redirect_stdout(out):
            result = func()
        return (result, out.getvalue())

    def test_store_and_hook(self):
        one, inserted = store.enqueue('line', 'line', 'key', 'U1', 'hello', {'text': 'hello'}, 1)
        self.assertTrue(inserted)
        self.assertEqual(store.enqueue('line', 'line', 'key', 'U1', 'hello', {}, 1), (one, False))
        self.assertEqual(len(store.history('line', 'U1')), 1)
        store.record_waiting('line', 'u')
        store.record_waiting('line', 'u')
        self.assertEqual(store.list_waiting()[0]['count'], 2)
        state = os.path.join(self.tmp.name, 'state')
        _, text = self.cli(hook_check.main, ['--state', state])
        self.assertEqual(json.loads(text)['new_ids'], [one])
        self.assertFalse(os.path.exists(state))
        self.cli(hook_check.main, ['--state', state, '--commit'])
        _, text = self.cli(hook_check.main, ['--state', state])
        self.assertEqual(json.loads(text)['new_ids'], [])
        store.mark_handled(one)
        self.cli(hook_check.main, ['--state', state, '--commit'])
        with open(state) as f:
            self.assertEqual(f.read(), '')
        os.remove(store.db_path())
        _, text = self.cli(hook_check.main, ['--state', state])
        self.assertEqual(json.loads(text)['pending'], 0)

    def test_allow_deny(self):
        self.config({'extra': 42, 'sources': {'line': {'type': 'line', 'allowed_ids': [], 'owner_id': 'owner'}}})
        store.record_waiting('line', 'u')
        self.cli(queue_tool.main, ['allow', 'line', 'u'])
        self.assertEqual(store.list_waiting(), [])
        with open(os.environ['MESSENGER_CONFIG']) as f:
            cfg = json.load(f)
        self.assertEqual(cfg['extra'], 42)
        self.assertEqual(cfg['sources']['line']['allowed_ids'], ['u'])
        self.cli(queue_tool.main, ['deny', 'line', 'u'])
        with open(os.environ['MESSENGER_CONFIG']) as f:
            self.assertEqual(json.load(f)['sources']['line']['allowed_ids'], [])
        self.cli(queue_tool.main, ['deny', 'line', 'owner'])
        with open(os.environ['MESSENGER_CONFIG']) as f:
            self.assertEqual(json.load(f)['sources']['line']['owner_id'], '')

    def test_commit_ids_records_only_the_announced_rows(self):
        a, _ = store.enqueue('line', 'line', 'ka', 'U1', 'a', {}, 1)
        b, _ = store.enqueue('line', 'line', 'kb', 'U1', 'b', {}, 2)
        state = os.path.join(self.tmp.name, 'woken')
        self.cli(hook_check.main, ['--state', state, '--commit-ids', str(a)])
        _, text = self.cli(hook_check.main, ['--state', state])
        self.assertEqual(json.loads(text)['new_ids'], [b])  # b arrived meanwhile: it still wakes Muse
        self.cli(hook_check.main, ['--state', state, '--commit-ids', str(b)])
        _, text = self.cli(hook_check.main, ['--state', state])
        self.assertEqual(json.loads(text)['new_ids'], [])

    def test_poller_auth_and_unknown(self):
        cfg = {'worker_url': self.base, 'fetch_token': 'local-token', 'sources': {'line': {'type': 'line', 'owner_id': 'owner', 'allowed_ids': ['allow']}, 'tg': {'type': 'telegram', 'owner_id': ''}, 'discord': {'type': 'discord', 'owner_id': 'owner'}}}
        self.config(cfg)

        def item(key, source, kind, event):
            return {'key': key, 'source': source, 'type': kind, 'event': event}
        Stub.items = [item('b', 'line', 'line', {'userId': 'owner', 'text': 'b'}), item('c', 'line', 'line', {'userId': 'allow', 'text': 'c'}), item('d', 'line', 'line', {'userId': 'stranger', 'text': 'secret'}), item('e', 'tg', 'telegram', {'fromId': 1, 'text': 'secret'}), item('f', 'discord', 'discord', {'userId': 'stranger', 'text': 'secret', 'applicationId': '123', 'interactionToken': 'local', 'timestamp': int(time.time() * 1000)}), item('g', 'unknown', 'line', {'text': 'g'})]
        result, out = self.cli(poller.main, [])
        self.assertEqual(result, 0)
        self.assertNotIn('local-token', out)
        self.assertEqual(len(store.list_events()), 2)
        self.assertEqual(len(store.list_waiting()), 3)
        ack = next((x for x in Stub.calls if x[1] == '/ack'))[2]['keys']
        self.assertIn('g', ack)  # an unknown source is dropped so it cannot block the queue
        self.assertEqual(len(ack), 6)
        self.assertIn('dropping event from a source this config does not know', out)
        deny = [x for x in Stub.calls if x[0] == 'PATCH' and x[1].endswith('/messages/@original')]
        self.assertEqual(len(deny), 1)
        self.assertEqual(deny[0][2]['allowed_mentions'], {'parse': []})
        with patch('store.enqueue', side_effect=Exception('secret')):
            Stub.calls = []
            Stub.items = [item('h', 'line', 'line', {'userId': 'owner', 'text': 'x'})]
            _, out = self.cli(poller.main, [])
            self.assertFalse(any((x[1] == '/ack' for x in Stub.calls)))
            self.assertNotIn('secret', out)

    def test_empty_allowlist_and_telegram_owner(self):
        self.config({'worker_url': self.base, 'fetch_token': 'example', 'sources': {'line': {'type': 'line', 'owner_id': 'owner', 'allowed_ids': []}, 'tg': {'type': 'telegram', 'owner_id': '7', 'allowed_ids': []}}})
        Stub.items = [{'key': 'a', 'source': 'line', 'type': 'line', 'event': {'userId': 'other', 'text': 'private'}}, {'key': 'b', 'source': 'tg', 'type': 'telegram', 'event': {'fromId': 7, 'text': 'hello'}}]
        result, out = self.cli(poller.main, [])
        self.assertEqual(result, 0)
        self.assertEqual([r['relay_key'] for r in store.list_events()], ['b'])
        self.assertEqual(store.list_waiting()[0]['sender'], 'other')
        self.assertIn('waiting=1', out)

if __name__ == '__main__':
    unittest.main()
