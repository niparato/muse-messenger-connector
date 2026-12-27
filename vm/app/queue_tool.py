#!/usr/bin/env python3
"""Inspect the queue and manage senders. Run queue_tool.py --help."""
import argparse
import json
import os
import tempfile
import poller
import store


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('list', 'pending-json'):
        a = sub.add_parser(name)
        a.add_argument('--source')
        a.add_argument('--limit', type=int, default=50)
        if name == 'list':
            a.add_argument('--all', action='store_true')
    a = sub.add_parser('show')
    a.add_argument('id', type=int)
    a = sub.add_parser('history')
    a.add_argument('source')
    a.add_argument('sender')
    a.add_argument('--limit', type=int, default=100)
    a.add_argument('--like', type=int)
    a = sub.add_parser('mark')
    a.add_argument('id', type=int)
    sub.add_parser('waiting')
    sub.add_parser('stats')
    for name in ('allow', 'deny', 'owner'):
        a = sub.add_parser(name)
        a.add_argument('source')
        a.add_argument('sender')
    args = p.parse_args()
    if args.cmd in ('allow', 'deny', 'owner'):
        with store.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            cfg = poller.load_config()
            source = cfg.get('sources', {}).get(args.source)
            if not isinstance(source, dict):
                print('source not found')
                return 1
            if args.cmd == 'owner':
                source['owner_id'] = args.sender
            else:
                ids = source.setdefault('allowed_ids', [])
                if args.cmd == 'allow' and args.sender not in [str(x) for x in ids]:
                    ids.append(args.sender)
                if args.cmd == 'deny':
                    source['allowed_ids'] = [x for x in ids if str(x) != args.sender]
                    if str(source.get('owner_id') or '') == args.sender:
                        source['owner_id'] = ''  # the poller lets the owner through whatever allowed_ids says
            path = os.path.realpath(poller.config_path())
            mode = os.stat(path).st_mode
            fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.config-')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                    os.chmod(temp, mode)
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
            if args.cmd in ('allow', 'owner'):
                store.remove_waiting(args.source, args.sender, conn=conn)
        print(args.cmd + ' ok')
        return 0
    if args.cmd == 'show':
        print(json.dumps(store.get(args.id), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == 'mark':
        print('marked' if store.mark_handled(args.id) else 'not found')
        return 0
    if args.cmd == 'waiting':
        for r in store.list_waiting():
            print('{source} {sender} count={count}'.format(**r))
        return 0
    if args.cmd == 'stats':
        with store.connect() as conn:
            row = conn.execute('SELECT count(*), coalesce(sum(handled=0),0), coalesce(sum(handled!=0),0) FROM events').fetchone()
        print('total=%d pending=%d handled=%d' % tuple(row))
        return 0
    if args.cmd == 'history':
        if args.like is not None:
            try:
                rows, unknown = store.history_like(args.source, args.sender, args.like, args.limit)
            except ValueError:
                print('conversation not found')
                return 1
        else:
            rows = store.history(args.source, args.sender, args.limit)
    else:
        rows = store.list_events(args.cmd == 'pending-json' or not args.all, args.limit, args.source)
    if args.cmd == 'pending-json':
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print('#%d [%s] %s %s: %s' % (
                r['id'], 'handled' if r['handled'] else 'pending', r['source'], r['sender'], r['text']))
    if args.cmd == 'history' and args.like is not None:
        print('unknown=%d' % unknown)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
