CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, name TEXT, display_path TEXT, first_seen INTEGER, last_seen INTEGER);
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY, project_id TEXT, cwd TEXT, title TEXT,
  first_ts INTEGER, last_ts INTEGER, requests INTEGER DEFAULT 0, subagent_requests INTEGER DEFAULT 0,
  input INTEGER DEFAULT 0, output INTEGER DEFAULT 0, cache_read INTEGER DEFAULT 0, cache_write INTEGER DEFAULT 0,
  thinking INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, unpriced_requests INTEGER DEFAULT 0, models_json TEXT DEFAULT '{}');
CREATE INDEX IF NOT EXISTS ix_sessions_project ON sessions(project_id, last_ts);
CREATE INDEX IF NOT EXISTS ix_sessions_last ON sessions(last_ts);
CREATE TABLE IF NOT EXISTS models (
  model_id TEXT PRIMARY KEY, family TEXT, display_name TEXT, first_seen INTEGER, last_seen INTEGER);
CREATE TABLE IF NOT EXISTS ingest_files (
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT DEFAULT 'transcript', project_id TEXT,
  is_subagent INTEGER DEFAULT 0, inode INTEGER, size INTEGER DEFAULT 0, "offset" INTEGER DEFAULT 0,
  mtime_ns INTEGER, last_ingested_at INTEGER, error TEXT, missing INTEGER DEFAULT 0,
  malformed_lines INTEGER DEFAULT 0, events_inserted INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS usage_events (
  id INTEGER PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, ts_ms INTEGER NOT NULL, session_id TEXT, agent_id TEXT,
  is_sidechain INTEGER DEFAULT 0, project_id TEXT, cwd TEXT, git_branch TEXT, model TEXT,
  input INTEGER DEFAULT 0, output INTEGER DEFAULT 0, cache_read INTEGER DEFAULT 0,
  cache_write_5m INTEGER DEFAULT 0, cache_write_1h INTEGER DEFAULT 0, cache_write_other INTEGER DEFAULT 0,
  thinking INTEGER DEFAULT 0, web_search INTEGER DEFAULT 0, web_fetch INTEGER DEFAULT 0,
  speed TEXT, inference_geo TEXT, service_tier TEXT, cost_usd REAL, pricing_version TEXT,
  source_file_id INTEGER, cc_version TEXT, usage_revisions INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_ev_ts ON usage_events(ts_ms);
CREATE INDEX IF NOT EXISTS ix_ev_session ON usage_events(session_id, ts_ms);
CREATE INDEX IF NOT EXISTS ix_ev_model ON usage_events(model, ts_ms);
CREATE INDEX IF NOT EXISTS ix_ev_project ON usage_events(project_id, ts_ms);
CREATE TABLE IF NOT EXISTS usage_hourly (
  hour_ms INTEGER NOT NULL, model TEXT NOT NULL, project_id TEXT NOT NULL,
  input INTEGER DEFAULT 0, output INTEGER DEFAULT 0, cache_read INTEGER DEFAULT 0,
  cache_write_5m INTEGER DEFAULT 0, cache_write_1h INTEGER DEFAULT 0, cache_write_other INTEGER DEFAULT 0,
  thinking INTEGER DEFAULT 0, web_search INTEGER DEFAULT 0, requests INTEGER DEFAULT 0,
  cost_usd REAL DEFAULT 0, unpriced_requests INTEGER DEFAULT 0,
  PRIMARY KEY (hour_ms, model, project_id));
CREATE TABLE IF NOT EXISTS cost_state (
  session_id TEXT PRIMARY KEY, observed_ms INTEGER, ts_ms INTEGER, total_cost_usd REAL,
  model_usage_json TEXT, source_file_id INTEGER);
CREATE TABLE IF NOT EXISTS limit_events (
  id INTEGER PRIMARY KEY, event_key TEXT UNIQUE, ts_ms INTEGER, limit_type TEXT, resets_at INTEGER,
  status TEXT, overage_status TEXT, session_id TEXT, source_file_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_limev_ts ON limit_events(ts_ms);
CREATE TABLE IF NOT EXISTS limit_snapshots (
  id INTEGER PRIMARY KEY, captured_at_ms INTEGER NOT NULL, window TEXT NOT NULL, used_pct REAL, resets_at INTEGER,
  used_usd REAL, limit_usd REAL, period TEXT, session_id TEXT NOT NULL DEFAULT '',
  UNIQUE(captured_at_ms, window, session_id));
CREATE INDEX IF NOT EXISTS ix_snap_window ON limit_snapshots(window, captured_at_ms);
CREATE TABLE IF NOT EXISTS pricing_versions (version TEXT PRIMARY KEY, source TEXT, fetched_at TEXT, json TEXT);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, rule TEXT, severity TEXT, title TEXT, detail_json TEXT, created_at INTEGER,
  status TEXT DEFAULT 'active', snoozed_until INTEGER, dedupe_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS alert_rules (rule TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, params_json TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS ingest_runs (
  id INTEGER PRIMARY KEY, started_at INTEGER, finished_at INTEGER, files INTEGER DEFAULT 0,
  inserted INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0, malformed INTEGER DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
