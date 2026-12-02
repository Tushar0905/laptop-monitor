# Architecture

Read `DATA_SOURCES.md` first — it explains *why* each rule below exists.

## Decision summary

| Concern | Choice | Why |
|---|---|---|
| Backend | Python 3.11+ (FastAPI + uvicorn; see `requirements.txt`) | Small, async, easy to test |
| File watching | `watchdog` (inotify) + 30 s cheap `stat()` safety sweep | Event-driven, no full rescans |
| Live push | Server-Sent Events (`text/event-stream`) | One-way, trivial, auto-reconnect |
| Storage | SQLite (WAL) in `<data dir>/ccc.sqlite3` | Local, single file, fast |
| Frontend | React 18 + TypeScript + Vite + Tailwind + Recharts | As requested |
| Frontend build | Built by `scripts/build-frontend.sh` into `frontend/dist/` (git-ignored; release archives include it) | Runtime needs Python only; `node_modules` is only needed to build |
| Bind | `127.0.0.1:8765` only | Never `0.0.0.0` |
| Docker | No | Not needed |

```
~/.claude/projects/**.jsonl ──inotify──▶ Watcher ─▶ Ingestor (incremental, checkpointed, dedup)
~/.claude/sessions/*.json   ──poll 5s──▶ LiveSessions                 │
data/statusline/*.jsonl  ◀── scripts/ccc-statusline (opt-in)           ▼
                                                            SQLite (events, rollups, limits…)
                                                                       │
                              Alert engine ◀───────────────────────────┤
                                                                       ▼
                        FastAPI  /api/*  +  /api/stream (SSE)  +  static frontend/dist
```

## Repository layout

```
ccc                         single CLI entrypoint (bash): start|stop|restart|status|ingest|reprice|backup|export|logs
backend/ccc/
  config.py                 settings (config/settings.json + env), paths, validation
  db.py                     connection, migrations runner, backup
  migrations/0001_init.sql  …
  pricing.py                load backend/ccc/data/pricing.json, cost_for(usage, model, ts)
  parser.py                 pure functions: line → ParsedRecord (no I/O)
  ingest.py                 file scanning, checkpoints, dedup, rollups
  watcher.py                watchdog observer + debounce + sweep
  live.py                   ~/.claude/sessions registry
  limits.py                 statusline snapshots + quota events
  alerts.py                 rules engine + notify-send
  admin_api.py              optional Admin API connector
  queries.py                all read queries for the API
  api.py                    FastAPI app, routes, SSE, security middleware
  events.py                 in-process pub/sub for SSE
backend/tests/              pytest; fixtures under backend/tests/fixtures/ (SYNTHETIC — labelled)
backend/ccc/data/pricing.json         versioned pricing (source URL + fetched date)
scripts/ccc-statusline      opt-in status line capture script
scripts/build-frontend.sh
frontend/                   React app (frontend/dist is built, git-ignored)
data/                       (git-ignored) db, backups, logs, statusline captures, pid
```

## Settings (`config/settings.json`, optional; defaults shown)

```json
{
  "port": 8765,
  "claude_dir": "~/.claude",
  "timezone": "local",
  "retention_days": 0,
  "backup_keep": 7,
  "collect_session_titles": false,
  "desktop_notifications": false,
  "alert_thresholds_pct": [50, 75, 90, 95],
  "spike_multiplier": 3.0,
  "model_dominance_pct": 80
}
```
`retention_days: 0` = keep raw events forever; when > 0, raw `usage_events` older than N days are pruned but `usage_hourly` rollups and `sessions`/`projects` aggregates are kept forever.

## Ingestion rules (correctness-critical)

1. **Allowed roots:** only files under `<claude_dir>/projects/` matching `*.jsonl`, resolved with `os.path.realpath` and re-checked to be inside the root (rejects symlink escapes). Files are opened read-only (`open(path,'rb')`). Never write anywhere under `~/.claude`.
2. **Checkpoint per file** (`ingest_files`): `path, inode, size, offset, mtime, last_ingested_at, error`. Read from `offset`; consume only bytes up to the last `\n`; new `offset` = byte after that `\n`. A trailing partial line is left for next time.
   * `inode` changed or `size < offset` → file was replaced/truncated → re-read from 0 (dedup makes this safe).
   * Missing file → mark `missing=1`; **never delete its events** (archived/rotated history is retained).
3. **Record handling** (in `parser.py`, pure):
   * Invalid JSON line → count in `ingest_files.malformed_lines`, skip.
   * `type=="assistant"` with `message.usage` and model != `<synthetic>` → **usage event**.
   * Any record with `quotaLimits` → **limit event** (`limit_events`).
   * `type=="cost-state"` → upsert `cost_state` (latest by record order / timestamp wins).
   * `type=="ai-title"` → stored only if `collect_session_titles` is true.
   * All other types ignored. **`message.content` is never read or stored.**
4. **Dedup:** `usage_events.event_key` UNIQUE = `message.id` → else `requestId` → else record `uuid`. `INSERT … ON CONFLICT(event_key) DO NOTHING`. If a later duplicate carries *different* usage (never observed), keep the row with larger `output_tokens` and increment `usage_revisions` — rollups are adjusted by the delta.
5. **Event fields:** `event_key, ts_ms (UTC epoch ms), session_id, agent_id, is_sidechain, project_id, cwd, git_branch, model, input, output, cache_read, cache_write_5m, cache_write_1h, cache_write_other (= total − 5m − 1h, ≥0), thinking, web_search, web_fetch, speed, inference_geo, service_tier, cost_usd (NULL if unpriced), pricing_version, source_file_id, cc_version`.
6. **Project identity:** the directory under `projects/` (e.g. `-home-user-example`) is the project key; `display_path` = first `cwd` seen in a *non-sidechain* record of that project (fallback: decode key). `name` = basename of display_path. Displayed paths replace `$HOME` with `~`.
7. **Rollups** (`usage_hourly`): key `(hour_utc_ms, model, project_id)`; columns = token sums, `requests`, `cost_usd`, `unpriced_requests`. Updated in the **same transaction** as the event insert, only for rows actually inserted. `sessions` table keeps per-session aggregates the same way (+ `first_ts, last_ts, models_json`). A `ccc verify` command recomputes rollups from events and reports any mismatch (used by tests).
8. **Transactions:** one transaction per file batch; checkpoint offset is committed in the same transaction as the events → crash-safe, idempotent.
9. **Watcher:** watchdog on `<claude_dir>/projects` recursive; events for `*.jsonl` are debounced 300 ms per file then ingested. Safety sweep every 30 s compares `(size, mtime, inode)` with checkpoints (stat only). After each ingest that inserted rows, publish SSE `usage` events. Target: dashboard updated ≤ 2 s after a line is flushed.
10. **Initial backfill** runs at startup in a background thread; API is available immediately and `/api/health` reports progress.

## Pricing

`backend/ccc/data/pricing.json`:
```json
{ "version": "2026-11-22", "source": "https://platform.claude.com/docs/en/about-claude/pricing",
  "fetched_at": "2026-11-22",
  "web_search_per_request": 0.01, "us_geo_multiplier": 1.1,
  "models": { "claude-opus-5-5": {"input":4,"cache_write_5m":5,"cache_write_1h":8,"cache_read":0.2,"output":20,
                                   "fast": {"input":8,"output":40}}, … ,
              "claude-haiku-5-5": {"input":0.1,…, "long_context": {"threshold_tokens":100000, "input":0.5,"cache_write_5m":0.625,"cache_write_1h":1,"cache_read":0.05,"output":2.5}} } ,
  "history": [] }
```
Prices are USD per million tokens. Fast mode: input/output from `fast`, cache multipliers applied to the fast input price (5m 1.25×, 1h 2×, read = model's read multiplier). `cache_write_other` priced as 5m. Model ids are matched exactly; a dated suffix (`-20251001`) is stripped before lookup. Unknown → `cost_usd = NULL`. `ccc reprice` recomputes every event's cost and rebuilds rollups.

## Limits

* `scripts/ccc-statusline`: reads stdin JSON, appends **only** `{captured_at_ms, session_id, model_id, rate_limits, cost.total_cost_usd}` as one line to `data/statusline/YYYY-MM-DD.jsonl` (created 0700/0600), prints a short status line (`5h 23% · 7d 41%`), exits 0 even on bad input, < 50 ms, no network. Users can chain an existing status line: `CCC_STATUSLINE_CHAIN="cmd"`.
* Backend ingests those files → `limit_snapshots(captured_at_ms, window, used_pct, resets_at, used_usd, limit_usd, period, session_id)`.
* "Current" value of a window = latest snapshot whose `resets_at` is in the future. Older → status `expired`. No snapshot ever → `unavailable`.

## SQLite schema (migration 0001)

Tables: `schema_migrations(version, applied_at)`, `projects`, `sessions`, `models(model_id, family, display_name, first_seen, last_seen)`, `usage_events`, `usage_hourly`, `cost_state`, `limit_events`, `limit_snapshots`, `pricing_versions(version, source, fetched_at, json)`, `alerts(id, rule, severity, title, detail_json, created_at, status[active|dismissed|snoozed|resolved], snoozed_until, dedupe_key)`, `alert_rules(rule, enabled, params_json)`, `ingest_files`, `ingest_runs(id, started_at, finished_at, files, inserted, duplicates, malformed, error)`, `kv(key, value)`.
Indexes: `usage_events(ts_ms)`, `(session_id, ts_ms)`, `(model, ts_ms)`, `(project_id, ts_ms)`; `usage_hourly` PK; `limit_snapshots(window, captured_at_ms)`.
Model family: `opus|sonnet|haiku|fable|mythos|other` from the id.

## HTTP API (all JSON, all under `/api`)

Common query params: `from`, `to` (ISO-8601 or epoch ms; default last 7 days), `models` (comma list), `project` (project id), `tz` (IANA, default settings). Every metric object carries `{"value": …, "source": "transcripts|cost_state|statusline|quota_events|admin_api|computed", "accuracy": "actual|estimate|derived|unavailable", "note": "…"}` where useful.

| Method & path | Returns |
|---|---|
| `GET /api/health` | `{status, version, db_path, backfill:{done, files_total, files_done}, last_ingest_at, last_event_at, watcher:{running, mode}, sources:[{id, name, status: ok|stale|unavailable|not_configured|error, detail, last_seen}]}` |
| `GET /api/overview?from&to&models&project` | `{range, previous_range, totals:{input, output, cache_read, cache_write, thinking, total, fresh_total, requests, sessions, cost_usd, unpriced_requests}, previous_totals:{…}, sparklines:{<metric>:[{t, v}]} (24 buckets), active_sessions, today:{…totals}, top_model, limits_summary}` |
| `GET /api/timeseries?from&to&bucket=hour|day|week|month&group=model|project|none&metric=tokens|cost|requests` | `{bucket, series:[{key, points:[{t, input, output, cache_read, cache_write, total, cost_usd, requests}]}]}` (local-tz bucket boundaries) |
| `GET /api/models?from&to` | `[{model, family, display_name, input, output, cache_read, cache_write_5m, cache_write_1h, thinking, total, requests, sessions, avg_tokens_per_request, avg_tokens_per_session, cost_usd, priced, share_pct, last_used, trend:[{t,v}]}]` |
| `GET /api/projects?from&to&sort=total|cost|last_activity` | `[{id, name, display_path, total, input, output, cache_read, cache_write, cost_usd, sessions, requests, models:{model: total}, last_activity, trend:[…]}]` |
| `GET /api/projects/{id}?from&to` | detail incl. daily + weekly series, sessions list |
| `GET /api/sessions?from&to&project&model&q&sort&order&page&page_size` | `{total, page, items:[{session_id, project_id, project_name, title|null, first_ts, last_ts, duration_ms, requests, models, input, output, cache_read, cache_write, total, cost_usd, subagent_requests, live:bool}]}` |
| `GET /api/sessions/{id}` | metadata, per-model breakdown, timeline (per-event ts + tokens, no content), subagents list, cost_state snapshot + reconciliation, source files + checkpoints |
| `GET /api/events?from&to&session&model&project&page&page_size` | paginated usage events (newest first) |
| `GET /api/live` | `{active_sessions:[{pid, session_id, project_name, status, updated_at, model_last}], recent_events:[last 50]}` |
| `GET /api/limits` | `{windows:[{window: five_hour|seven_day|spend_limit, status: current|expired|unavailable, used_pct, resets_at, used_usd, limit_usd, period, last_verified_at, source, accuracy}], limit_events:[{ts, limit_type, resets_at, status, overage_status, session_id}], api_rate_limits:{status:"unavailable", note}, remaining_tokens:{status:"unavailable", note}, per_model_quota:{status:"unavailable", note}, statusline_configured: bool, setup_instructions}` |
| `GET /api/analytics?from&to` | `{peak_hours:[{hour_of_day, total}], peak_days, avg_daily, avg_per_session, most_used_model, top_project, growth_pct (vs previous equal period), projected_month:{tokens, cost_usd, method}, heatmap:[{dow, hour, total}]}` |
| `GET /api/drilldown?level=year|month|day|session&key=…` | children with totals (year→months→days→sessions→events) |
| `GET /api/cost?from&to` | per model/project/session cost, daily cost, cache savings `{actual_cost, cost_without_cache, savings}`, cost per request/session, model comparison (cost per 1k output) |
| `GET /api/reconciliation` | per session × model: transcript vs cost_state tokens and $, `unattributed` deltas |
| `GET /api/search?q=` | `{sessions, projects, models, dates}` (max 10 each) |
| `GET /api/alerts?status=` / `POST /api/alerts/{id}/dismiss` / `POST /api/alerts/{id}/snooze {minutes}` | alert list/history and actions |
| `GET /api/settings` / `PUT /api/settings` | settings (validated) + alert rules |
| `GET /api/pricing` | current pricing json + versions |
| `GET /api/export?kind=events|sessions|daily&format=csv|json&from&to` | file download |
| `GET /api/stream` | SSE: `event: usage` `{count, last_ts, models}`; `event: live` (session registry changed); `event: limits`; `event: alert`; `event: health`; heartbeat comment every 15 s |

## Security

* Bind `127.0.0.1` only; refuse to start if settings ask for anything else unless `--i-know-this-exposes-data`.
* Middleware rejects requests whose `Host` is not `127.0.0.1:<port>` / `localhost:<port>` (DNS-rebinding defence).
* Mutating requests (`POST/PUT/DELETE`) require header `X-CCC-Token` equal to a random token in `data/token` (0600), which the server injects into `index.html` as `<meta name="ccc-token">`. Also require `Origin`, if present, to match.
* No CORS. Static files served only from `frontend/dist`.
* Logs never contain message content, credentials or full home paths beyond what is displayed.
* Desktop notifications via `notify-send` (subprocess, argument list, no shell).


---

# Laptop monitoring (added 2026-11-23)

```
psutil + /proc + /sys ──1 s──▶ SystemMonitor ──▶ RAM ring (900 × 1 s) ──▶ /api/system/series, SSE `system`
        nvidia-smi (if driver)        │                └─ per-minute min/avg/max ─▶ sys_minute ─hourly─▶ sys_hourly
                                      ├─ /proc scan 2 s ─▶ SSE `procs`, /api/system/processes, proc_minute (top 10 CPU + top 10 RAM / min)
                                      ├─ statvfs 10 s ─▶ storage snapshot, disk_usage_samples every 10 min
                                      └─ AlertEngine.evaluate_system every 15 s (sustained-window rules, episodes, 30 min cooldown, auto-resolve)
```

* `backend/ccc/sysmon.py` — collectors (`Hardware`), redaction/categorisation, `SystemMonitor` (tick loop, aggregation, history queries).
* Migration `0002_system.sql`: `sys_minute`, `sys_hourly`, `disk_usage_samples`, `proc_minute`.
* Retention settings: `sys_minute_retention_days` (14), `sys_hourly_retention_days` (365), `proc_retention_days` (7). Pruned hourly.
  Raw 1 s samples are never written to disk.
* History queries pick the source by range: ≤ 15 min → RAM ring (1 s), ≤ 3 days and within minute retention → `sys_minute`
  (bucketed to ≤ 400 points), else `sys_hourly`. Each returns min/avg/max and peak time.
* Process safety: no kill/renice endpoints exist; `/api/system/processes/{pid}` is GET-only. Command lines pass through
  `redact_args` (sensitive flags/env assignments, URL credentials, token query params, known key prefixes, long opaque strings).
* Alert rules added: `cpu_high`, `ram_high`, `swap_high`, `storage_high`, `cpu_temp_high`, `gpu_temp_high`, `gpu_mem_high`,
  `net_high`, `battery_low`, `token_spike`, `ingest_stalled` (params editable via `/api/settings`). Windows must be ≥ 80 %
  covered by samples before a rule can fire.
* Provider split: `provider=claude|fable` query param on all AI endpoints, `/api/providers`.

## Service

`ccc start` installs and starts the per-user service through the platform layer (Linux: systemd **user** unit
`laptop-monitor.service`, `Restart=on-failure`, `MemoryMax=400M`, `Nice=5`, idle I/O class, `NoNewPrivileges`; macOS
LaunchAgent and a Windows HKCU Run-key entry arrive in phase 3). Logs: `<data dir>/logs/ccc.log` (rotating 5 MB × 3).
Without a service manager `ccc start` falls back to a detached background process with a pid file.
