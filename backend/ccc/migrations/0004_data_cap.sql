-- Traffic that happened before tracking started (kernel counters since boot at the first sample), so the
-- billing-cycle total includes it. Spread evenly over [from_ms, to_ms] when a cycle starts inside that span.
CREATE TABLE IF NOT EXISTS net_usage_backfill(
  iface TEXT NOT NULL,
  from_ms INTEGER NOT NULL,
  to_ms INTEGER NOT NULL,
  rx INTEGER NOT NULL,
  tx INTEGER NOT NULL,
  PRIMARY KEY(iface, from_ms)
);
