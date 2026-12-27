#!/usr/bin/env python3
"""Check new queue entries for the hook. Run hook_check.py [--commit | --commit-ids 1,2,3].

--commit marks every pending row as woken. --commit-ids marks only the given rows, so the hook
can record exactly the rows it woke Muse for, after the wake went through.
"""
import argparse
from contextlib import closing
import json
import os
import sqlite3
import tempfile
from pathlib import Path

import store

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', default=os.path.expanduser('~/hooks/state/messenger_woken_ids.txt'))
    parser.add_argument('--commit', action='store_true')
    parser.add_argument('--commit-ids', default=None)
    args = parser.parse_args()
    db = os.path.join(os.environ.get('MESSENGER_DATA_DIR') or os.path.join(store.BASE_DIR, 'data'), 'queue.db')
    rows = []
    if os.path.exists(db):
        with closing(sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            rows = conn.execute('SELECT id, source FROM events WHERE handled=0 ORDER BY id').fetchall()
    try:
        with open(args.state, encoding='utf-8') as f: old = set(f.read().splitlines())
    except FileNotFoundError:
        old = set()
    new = [(i, s) for i, s in rows if str(i) not in old]
    if args.commit or args.commit_ids is not None:
        woken = {str(i) for i, _ in new} if args.commit else set(filter(None, args.commit_ids.split(',')))
        os.makedirs(os.path.dirname(os.path.abspath(args.state)), exist_ok=True)
        # Only still-pending rows are kept, so the file never grows past the queue.
        fd, temp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(args.state)), prefix='.woken-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.writelines(str(i) + '\n' for i, _ in rows if str(i) in old or str(i) in woken)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, args.state)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    print(json.dumps({'new_ids':[i for i, _ in new], 'sources':list(dict.fromkeys(s for _, s in new)), 'pending':len(rows)}))

if __name__ == '__main__': main()
