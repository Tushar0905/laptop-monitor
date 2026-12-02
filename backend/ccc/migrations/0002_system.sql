-- Laptop monitoring: per-minute aggregates (raw 1 s samples live only in RAM), hourly rollups,
-- per-mount capacity samples and per-minute top processes.
CREATE TABLE IF NOT EXISTS sys_minute(
  ts_ms INTEGER PRIMARY KEY,          -- minute start, UTC epoch ms
  n INTEGER NOT NULL,                 -- number of 1 s samples aggregated
  metrics_json TEXT NOT NULL          -- {metric: [min, avg, max]}
);
CREATE TABLE IF NOT EXISTS sys_hourly(
  ts_ms INTEGER PRIMARY KEY,          -- hour start, UTC epoch ms
  n INTEGER NOT NULL,
  metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS disk_usage_samples(
  ts_ms INTEGER NOT NULL,
  mountpoint TEXT NOT NULL,
  device TEXT, fstype TEXT,
  total INTEGER, used INTEGER, free INTEGER,
  PRIMARY KEY(ts_ms, mountpoint)
);
CREATE TABLE IF NOT EXISTS proc_minute(
  ts_ms INTEGER NOT NULL,
  pid INTEGER NOT NULL,
  name TEXT, category TEXT,
  cpu_avg REAL, cpu_max REAL, rss_max INTEGER, gpu_mem INTEGER,
  PRIMARY KEY(ts_ms, pid)
);
CREATE INDEX IF NOT EXISTS proc_minute_name ON proc_minute(name, ts_ms);
CREATE INDEX IF NOT EXISTS disk_usage_mount ON disk_usage_samples(mountpoint, ts_ms);
