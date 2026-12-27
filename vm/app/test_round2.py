"""Local tests for secret files and source filtering; run with unittest discover."""
import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

import poller
import secrets_tool
import queue_tool
import store
import urllib.error


class RegressionTests(unittest.TestCase):
    def test_config_preserves_permissions_and_locks(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_CONFIG': os.path.join(d, 'config'), 'MESSENGER_DATA_DIR': d}):
            path = os.environ['MESSENGER_CONFIG']
            with open(path, 'w') as f: json.dump({'sources': {'s': {'type': 'line'}}}, f)
            os.chmod(path, 0o640)
            with patch.object(store, 'remove_waiting', wraps=store.remove_waiting) as remove, patch('sys.argv', ['queue_tool.py', 'allow', 's', 'x']):
                self.assertEqual(queue_tool.main(), 0)
                self.assertIsNotNone(remove.call_args.kwargs.get('conn'))
            if os.name == 'posix': self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)

    def test_config_link_parent_and_lock(self):
        import subprocess
        import sys
        import time
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            os.makedirs(os.path.join(d, 'target', 'child'))
            try:
                os.symlink(os.path.join(d, 'target', 'child'), os.path.join(d, 'link'), target_is_directory=True)
            except OSError:
                self.skipTest('creating symlinks is unavailable')
            config = os.path.join(d, 'link', '..', 'config')
            path = os.path.realpath(config)
            with open(path, 'w') as f: json.dump({'sources': {'s': {'type': 'line'}}}, f)
            env = dict(os.environ, MESSENGER_CONFIG=config)
            with store.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                process = subprocess.Popen([sys.executable, queue_tool.__file__, 'allow', 's', 'second'], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    time.sleep(0.3)
                    self.assertIsNone(process.poll())
                    with open(path, 'w') as f: json.dump({'sources': {'s': {'type': 'line', 'allowed_ids': ['first']}}}, f)
                    conn.commit()
                    stdout, stderr = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 0, stderr)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
            with open(path) as f: self.assertEqual(json.load(f)['sources']['s']['allowed_ids'], ['first', 'second'])

    def test_secret_new_race_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_SECRETS_DIR': d}):
            path = os.path.join(d, 'key')
            link = os.link
            def race(src, dst):
                with open(dst, 'w') as f: f.write('other')
                link(src, dst)
            with patch('sys.argv', ['secrets_tool.py', 'new', 'key']), patch('os.link', side_effect=race):
                self.assertEqual(secrets_tool.main(), 1)
            with open(path) as f: self.assertEqual(f.read(), 'other')
            self.assertEqual(os.listdir(d), ['key'])

    def test_secret_symlink_target_is_preserved(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_SECRETS_DIR': d}):
            target, path = os.path.join(d, 'target'), os.path.join(d, 'key')
            with open(target, 'w') as f: f.write('old')
            try: os.symlink(target, path)
            except OSError: self.skipTest('creating symlinks is unavailable')
            with patch('sys.argv', ['secrets_tool.py', 'new', 'key', '--force']): self.assertEqual(secrets_tool.main(), 0)
            with open(target) as f: self.assertEqual(f.read(), 'old')
            self.assertFalse(os.path.islink(path))

    def test_secret_failure_is_atomic(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_SECRETS_DIR': d}):
            path = os.path.join(d, 'key')
            with open(path, 'w') as f: f.write('old')
            with patch('sys.argv', ['secrets_tool.py', 'new', 'key', '--force']), patch('os.replace', side_effect=OSError):
                self.assertEqual(secrets_tool.main(), 1)
            with open(path) as f: self.assertEqual(f.read(), 'old')
            self.assertEqual(os.listdir(d), ['key'])

    def test_hook_state_failure_is_atomic(self):
        import hook_check
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            path = os.path.join(d, 'state')
            with open(path, 'w') as f: f.write('old\n')
            with patch('sys.argv', ['hook_check.py', '--state', path, '--commit']), patch('os.replace', side_effect=OSError):
                with self.assertRaises(OSError): hook_check.main()
            with open(path) as f: self.assertEqual(f.read(), 'old\n')
            self.assertEqual(sorted(os.listdir(d)), ['state'])

    def test_hook_lock_append(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'hook', 'messenger_new_event.sh')
        with open(path, encoding='utf-8') as f: self.assertIn('exec 9>>', f.read())

    def test_history_newest_and_conversation(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            ids = [store.enqueue('tg', 'telegram', str(i), 'u', str(i), event, i)[0] for i, event in enumerate([{'chatId': 1}, {'chatId': 2}, {}, {'chatId': 1}])]
            self.assertEqual([r['id'] for r in store.history('tg', 'u', 2)], ids[-2:])
            with patch('sys.argv', ['queue_tool.py', 'history', 'tg', 'u', '--like', str(ids[0])]), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(queue_tool.main(), 0)
            self.assertIn('#%d ' % ids[3], out.getvalue())
            self.assertNotIn('#%d ' % ids[1], out.getvalue())
            self.assertIn('unknown=1', out.getvalue())

    def test_history_all_conversation_kinds_and_unknown_reference(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            for kind, events in [('line', [{'sourceType': 'user', 'userId': 'u'}, {'sourceType': 'group', 'groupId': 'g'}, {'sourceType': 'room', 'roomId': 'r'}, {'userId': 'u'}]), ('discord', [{'channelId': 'a'}, {'channelId': 'b'}, {'channelId': 'a'}, {}])]:
                ids = [store.enqueue(kind, kind, kind + str(i), 'u', '', event, 0)[0] for i, event in enumerate(events)]
                rows, unknown = store.history_like(kind, 'u', ids[0])
                self.assertEqual([r['id'] for r in rows], [ids[0]] if kind == 'line' else [ids[0], ids[2]])
                self.assertEqual(unknown, 1)
                self.assertEqual(store.history_like(kind, 'u', ids[3]), ([], 1))

    def test_event_json_is_not_exposed(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            row, _ = store.enqueue('s', 'line', 'key', 'u', '', {'replyToken': 'x'}, 0)
            data = store.get(row)
            self.assertNotIn('event_json', data)
            self.assertEqual(data['event']['replyToken'], 'x')

    def test_stats_uses_sql(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'MESSENGER_DATA_DIR': d}):
            store.enqueue('s', 'line', 'key', 'u', '', {}, 0)
            with patch('store.list_events', side_effect=AssertionError), patch('sys.argv', ['queue_tool.py', 'stats']), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(queue_tool.main(), 0)
            self.assertIn('total=1 pending=1 handled=0', out.getvalue())


class RoundTwoTests(unittest.TestCase):
    def test_secrets(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'MESSENGER_SECRETS_DIR': directory}):
            def run(*args):
                output = io.StringIO()
                with patch('sys.argv', ['secrets_tool.py', *args]), contextlib.redirect_stdout(output):
                    status = secrets_tool.main()
                return status, output.getvalue()

            status, output = run('new', 'key')
            self.assertEqual(status, 0)
            path = os.path.join(directory, 'key')
            with open(path, encoding='utf-8') as f:
                first = f.read().strip()
            self.assertNotIn(first, output)
            status, output = run('new', 'key')
            self.assertEqual(status, 1)
            self.assertIn('already exists', output)
            with open(path, encoding='utf-8') as f:
                self.assertEqual(f.read().strip(), first)
            self.assertEqual(run('exists', 'key')[0], 0)
            self.assertEqual(run('exists', 'missing')[0], 1)
            self.assertEqual(run('new', 'key', '--force')[0], 0)
            with open(path, encoding='utf-8') as f:
                self.assertNotEqual(first, f.read().strip())
            with patch('getpass.getpass', return_value=' secret value '):
                status, output = run('read', 'key')
            self.assertEqual(status, 0)
            self.assertNotIn('secret value', output)
            with open(path, encoding='utf-8') as f:
                self.assertEqual(f.read().strip(), 'secret value')
            with patch('getpass.getpass', return_value='  '):
                self.assertEqual(run('read', 'key')[0], 1)
            with open(path, encoding='utf-8') as f:
                self.assertEqual(f.read().strip(), 'secret value')

    @unittest.skipUnless(os.name == 'posix', 'POSIX permissions only')
    def test_secret_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            secrets_dir = os.path.join(directory, 'secrets')
            with patch.dict(os.environ, {'MESSENGER_SECRETS_DIR': secrets_dir}):
                with patch('sys.argv', ['secrets_tool.py', 'new', 'key']):
                    self.assertEqual(secrets_tool.main(), 0)
            self.assertEqual(stat.S_IMODE(os.stat(secrets_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(secrets_dir, 'key')).st_mode), 0o600)

    def test_poller_token_file_and_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'fetch')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('file-token\nignored\n')
            cfg = {'worker_url': 'https://example.invalid', 'fetch_token': 'wrong',
                   'fetch_token_file': path, 'sources': {'my-source': {'type': 'line'}, 'tg': {'type': 'telegram'}}}
            with patch.object(poller, 'load_config', return_value=cfg), patch.object(poller, 'request_json', return_value=[]) as request:
                self.assertEqual(poller.main(), 0)
            request.assert_called_once_with('https://example.invalid/pending?sources=my-source%2Ctg', 'file-token')
            cfg['fetch_token_file'] = path + '-missing'
            with patch.object(poller, 'load_config', return_value=cfg):
                self.assertEqual(poller.main(), 1)

    def test_poller_failure_reasons_do_not_expose_secrets(self):
        config = {'worker_url': 'https://example.invalid', 'fetch_token': 'private-token',
                  'sources': {'line': {'type': 'line'}}}
        error = urllib.error.HTTPError('https://example.invalid/private-token', 401,
                                       'private-token', {}, io.BytesIO())
        output = io.StringIO()
        with patch.object(poller, 'load_config', return_value=config), \
             patch.object(poller, 'request_json', side_effect=error), contextlib.redirect_stdout(output):
            self.assertEqual(poller.main(), 1)
        self.assertIn('HTTPError', output.getvalue())
        self.assertIn('401', output.getvalue())
        self.assertNotIn('private-token', output.getvalue())

    def test_no_configured_sources(self):
        config = {'worker_url': 'https://example.invalid', 'fetch_token': 'token', 'sources': {}}
        with patch.object(poller, 'load_config', return_value=config), \
             patch.object(poller, 'request_json') as request:
            self.assertEqual(poller.main(), 0)
        request.assert_not_called()

    def test_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'config.json')
            config = {'worker_url': 'example', 'sources': {'tg': {'type': 'telegram', 'allowed_ids': ['other']}}}
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(config, f)
            with patch.dict(os.environ, {'MESSENGER_CONFIG': path, 'MESSENGER_DATA_DIR': directory}):
                store.record_waiting('tg', '123')
                with patch('sys.argv', ['queue_tool.py', 'owner', 'tg', '123']):
                    self.assertEqual(queue_tool.main(), 0)
                with open(path, encoding='utf-8') as f:
                    updated = json.load(f)
                self.assertEqual(updated['sources']['tg']['owner_id'], '123')
                self.assertEqual(updated['sources']['tg']['allowed_ids'], ['other'])
                self.assertEqual(updated['worker_url'], 'example')
                self.assertEqual(store.list_waiting(), [])
