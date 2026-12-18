"""SQLite queue helpers; imported by the poller and queue tools."""
import json
import os
import sqlite3
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, kind TEXT NOT NULL,
 relay_key TEXT UNIQUE, sender TEXT NOT NULL DEFAULT '', text TEXT NOT NULL,
 event_json TEXT NOT NULL, timestamp INTEGER, handled INTEGER NOT NULL DEFAULT 0,
 handled_at INTEGER, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS waiting (
 source TEXT NOT NULL, sender TEXT NOT NULL, first_seen INTEGER NOT NULL,
 last_seen INTEGER NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(source,sender)
);
"""
def data_dir():
    d = os.environ.get('MESSENGER_DATA_DIR') or os.path.join(BASE_DIR, 'data')
    os.makedirs(d, exist_ok=True)
    return d

def db_path():
    return os.path.join(data_dir(), 'queue.db')

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()

def connect():
    conn = sqlite3.connect(db_path(), factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn

def enqueue(source, kind, relay_key, sender, text, event, timestamp):
    with connect() as conn:
        cur = conn.execute('INSERT OR IGNORE INTO events (source,kind,relay_key,sender,text,event_json,timestamp,created_at) VALUES (?,?,?,?,?,?,?,?)', (source, kind, relay_key, str(sender or ''), text, json.dumps(event, ensure_ascii=False), timestamp, int(time.time())))
        if cur.rowcount:
            return cur.lastrowid, True
        row = conn.execute('SELECT id FROM events WHERE relay_key=?', (relay_key,)).fetchone()
        return row['id'] if row else None, False

def _row(row):
    if row is None:
        return None
    result = dict(row)
    result['event'] = json.loads(result['event_json'])
    return result

def get(row_id):
    with connect() as conn:
        return _row(conn.execute('SELECT * FROM events WHERE id=?', (row_id,)).fetchone())

def list_events(only_pending=True, limit=50, source=None):
    clauses, args = [], []
    if only_pending:
        clauses.append('handled=0')
    if source is not None:
        clauses.append('source=?')
        args.append(source)
    args.append(limit)
    with connect() as conn:
        return [_row(r) for r in conn.execute('SELECT * FROM events' + (' WHERE ' + ' AND '.join(clauses) if clauses else '') + ' ORDER BY id LIMIT ?', args)]

def history(source, sender, limit=100):
    with connect() as conn:
        return [_row(r) for r in conn.execute('SELECT * FROM events WHERE source=? AND sender=? ORDER BY id LIMIT ?', (source, str(sender), limit))]

def mark_handled(row_id):
    with connect() as conn:
        return conn.execute('UPDATE events SET handled=1, handled_at=? WHERE id=?', (int(time.time()), row_id)).rowcount > 0

def record_waiting(source, sender):
    now = int(time.time())
    with connect() as conn:
        conn.execute('INSERT INTO waiting VALUES (?,?,?,?,1) ON CONFLICT(source,sender) DO UPDATE SET last_seen=excluded.last_seen,count=count+1', (source, str(sender), now, now))

def list_waiting():
    with connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM waiting ORDER BY first_seen,source,sender')]

def remove_waiting(source, sender):
    with connect() as conn:
        conn.execute('DELETE FROM waiting WHERE source=? AND sender=?', (source, str(sender)))
