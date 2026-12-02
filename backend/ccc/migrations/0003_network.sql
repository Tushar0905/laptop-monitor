-- Network monitoring: laptop data usage per local hour, per-app TCP usage per day, devices seen on the LAN,
-- and connection quality (latency / loss) samples.
CREATE TABLE IF NOT EXISTS net_usage_hourly(
  hour_ms INTEGER NOT NULL,           -- start of the LOCAL hour, epoch ms
  iface TEXT NOT NULL,
  rx INTEGER NOT NULL DEFAULT 0,      -- bytes received in that hour
  tx INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(hour_ms, iface)
);
CREATE TABLE IF NOT EXISTS net_counter_state(
  iface TEXT PRIMARY KEY,             -- last kernel counters seen, so a service restart doesn't lose usage
  boot_s INTEGER NOT NULL,
  rx INTEGER NOT NULL,
  tx INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS net_app_daily(
  day TEXT NOT NULL,                  -- local date YYYY-MM-DD
  name TEXT NOT NULL,                 -- process name ('other users' when the owner can't be seen)
  rx INTEGER NOT NULL DEFAULT 0,
  tx INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, name)
);
CREATE TABLE IF NOT EXISTS lan_devices(
  mac TEXT PRIMARY KEY,
  ip TEXT, hostname TEXT, vendor TEXT,
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  scans_seen INTEGER NOT NULL DEFAULT 0,
  name_checked_at INTEGER
);
CREATE TABLE IF NOT EXISTS net_quality(
  ts_ms INTEGER PRIMARY KEY,
  gw_ms REAL, gw_loss REAL,
  inet_ms REAL, inet_loss REAL,
  signal_dbm REAL
);
