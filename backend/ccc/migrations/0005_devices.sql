-- Linked phones. Only the SHA-256 hash of each device token is stored; the token itself is shown to the phone once.
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  last_seen INTEGER,
  can_upload INTEGER NOT NULL DEFAULT 1
);
