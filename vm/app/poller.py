#!/usr/bin/env python3
"""Poll the relay and save authorized events. Run: python3 poller.py."""
import json
import os
import urllib.request
import urllib.parse
import urllib.error
import store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Discord may block HTTP clients whose User-Agent is not "DiscordBot (url, version)".
DISCORD_USER_AGENT = 'DiscordBot (muse-messenger-connector, 1.0)'
MAX_DENIALS = 5  # per poll: more strangers in one go only wait, so the owner's messages are not held up


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError('redirect refused')


def discord_deny(event, text):
    """Answer a slash command from someone not allowed: replace its "thinking..." with text.

    Uses the interaction's own token, so no bot token is needed here.
    """
    base = os.environ.get('MESSENGER_DISCORD_API_BASE', 'https://discord.com/api/v10').rstrip('/')
    url = (base + '/webhooks/' + urllib.parse.quote(str(event['applicationId']), safe='') + '/'
           + urllib.parse.quote(event['interactionToken'], safe='') + '/messages/@original')
    body = json.dumps({'content': text, 'allowed_mentions': {'parse': []}}).encode('utf-8')
    headers = {'Content-Type': 'application/json', 'User-Agent': DISCORD_USER_AGENT}
    req = urllib.request.Request(url, data=body, headers=headers, method='PATCH')
    # A short timeout: denials run inside the poll, and a slow one would hold the owner's messages back.
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=5) as resp:
        resp.read()


def config_path():
    return os.environ.get('MESSENGER_CONFIG') or os.path.join(BASE_DIR, 'config.json')

def load_config():
    if os.path.exists(config_path()):
        with open(config_path(), encoding='utf-8') as f:
            return json.load(f)
    return {}

def request_json(url, token, method='GET', body=None):
    headers = {'Authorization': 'Bearer ' + token, 'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36', 'Accept': 'application/json'}
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # No redirects: urllib would resend the Authorization header (the fetch token) to the new host.
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as resp:
        return json.loads(resp.read().decode('utf-8'))

def error_reason(error):
    reason = type(error).__name__
    if isinstance(error, urllib.error.HTTPError):
        reason += ' HTTP ' + str(error.code)
    return reason

def main():
    cfg = load_config()
    url, token = (cfg.get('worker_url') or '').rstrip('/'), cfg.get('fetch_token') or ''
    if cfg.get('fetch_token_file'):
        path = os.path.expanduser(cfg['fetch_token_file'])
        try:
            with open(path, encoding='utf-8') as f:
                token = f.readline().strip()
        except (OSError, UnicodeError):
            print('cannot read fetch token file: ' + path)
            return 1
    if not url or not token:
        print('worker relay not configured')
        return 0
    names = list(cfg.get('sources', {}))
    if not names:
        print('no sources configured')
        return 0
    try:
        query = '?' + urllib.parse.urlencode({'sources': ','.join(names)})
        items = request_json(url + '/pending' + query, token)
    except Exception as e:
        print('fetch failed: ' + error_reason(e))
        return 1
    if not isinstance(items, list):
        print('unexpected /pending response')
        return 1
    stored = duplicates = waiting = skipped = denied = 0
    ack = []
    for item in items:
        key, source, kind = item.get('key'), item.get('source'), item.get('type')
        event = item.get('event') or {}
        config = cfg.get('sources', {}).get(source)
        if not key or not isinstance(config, dict) or config.get('type') != kind:
            # Acked and dropped: left in the Worker, 100 of these would fill every /pending page
            # and hold back all correctly configured messages behind them.
            print('dropping event from a source this config does not know (check sources): ' + str(source))
            skipped += 1
            if key:
                ack.append(key)
            continue
        sender_id = event.get('fromId') if kind == 'telegram' else event.get('userId')
        sender = str(sender_id) if sender_id is not None else ''
        try:
            owner = str(config.get('owner_id') or '')
            allowed = {str(x) for x in config.get('allowed_ids', [])}
            if not owner or (sender != owner and sender not in allowed):
                store.record_waiting(source, sender)
                waiting += 1
                if kind == 'discord' and denied < MAX_DENIALS:
                    denied += 1
                    try:
                        discord_deny(event, config.get('deny_text', 'この bot は許可された人だけが使えます。'))
                    except Exception:
                        # Do not block ack: an unauthorized sender would otherwise stall polling.
                        print('discord denial failed')
                ack.append(key)
                continue
            _, inserted = store.enqueue(source, kind, key, sender, event.get('text', ''), event, event.get('timestamp'))
            if inserted:
                stored += 1
            else:
                duplicates += 1
            ack.append(key)
        except Exception as e:
            print('store failed; leaving event unacked: ' + error_reason(e))
            skipped += 1
    try:
        if ack:
            request_json(url + '/ack', token, method='POST', body={'keys': ack})
    except Exception as e:
        print('ack failed: ' + error_reason(e))
        return 1
    print('polled: fetched=%d stored=%d duplicates=%d waiting=%d skipped=%d acked=%d' % (len(items), stored, duplicates, waiting, skipped, len(ack)))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
