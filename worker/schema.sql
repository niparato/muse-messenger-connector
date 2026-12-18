-- Pending events from all configured sources; the VM poller deletes rows it has taken.
CREATE TABLE IF NOT EXISTS events (
  key TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  text TEXT NOT NULL,
  ts INTEGER,
  message_id TEXT NOT NULL,
  source TEXT NOT NULL,
  kind TEXT NOT NULL,
  event_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts, key);
