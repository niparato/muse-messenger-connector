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
