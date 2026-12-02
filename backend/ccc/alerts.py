"""Alert rules engine. Pure DB reads/writes + optional notify-send (argument list, no shell)."""
from __future__ import annotations
import json, logging, shutil, sqlite3, subprocess, threading, time

log = logging.getLogger("ccc.alerts")
DEFAULT_RULES = {
    "limit_threshold": {"enabled": 1, "params": {}},
    "limit_hit": {"enabled": 1, "params": {"lookback_hours": 24}},
    "cost_spike": {"enabled": 1, "params": {"min_usd": 1.0}},
    "model_dominance": {"enabled": 1, "params": {"min_requests": 20}},
    "unpriced_model": {"enabled": 1, "params": {}},
    "ingest_error": {"enabled": 1, "params": {}},
    # laptop / pipeline rules (evaluated by evaluate_system every 15 s from the 1 s RAM ring buffer)
    "cpu_high": {"enabled": 1, "params": {"pct": 90, "minutes": 5}},
    "ram_high": {"enabled": 1, "params": {"pct": 85, "minutes": 2}},
    "swap_high": {"enabled": 1, "params": {"pct": 80, "minutes": 5}},
    "storage_high": {"enabled": 1, "params": {"pct": 85}},
    "cpu_temp_high": {"enabled": 1, "params": {"celsius": 95, "minutes": 3}},
    "gpu_temp_high": {"enabled": 1, "params": {"celsius": 85, "minutes": 2}},
    "cpu_throttling": {"enabled": 1, "params": {"pct": 25, "minutes": 5}},
    "gpu_mem_high": {"enabled": 1, "params": {"pct": 90, "minutes": 2}},
    "net_high": {"enabled": 1, "params": {"mbytes_per_s": 50, "minutes": 5}},
    "battery_low": {"enabled": 1, "params": {"pct": 15}},
    "token_spike": {"enabled": 1, "params": {"multiplier": 3.0, "min_tokens": 2000000}},
    "ingest_stalled": {"enabled": 1, "params": {"minutes": 5}},
}
SYSTEM_RULES = ("cpu_throttling", "cpu_high", "ram_high", "swap_high", "storage_high", "cpu_temp_high", "gpu_temp_high", "gpu_mem_high",
                "net_high", "battery_low", "token_spike", "ingest_stalled")
COOLDOWN_MS = 30 * 60_000
HOUR = 3_600_000


def seed_rules(conn: sqlite3.Connection):
    for r, d in DEFAULT_RULES.items():
        conn.execute("INSERT OR IGNORE INTO alert_rules VALUES(?,?,?)", (r, d["enabled"], json.dumps(d["params"])))


class AlertEngine:
    def __init__(self, settings, conn: sqlite3.Connection, bus=None):
        self.s, self.conn, self.bus = settings, conn, bus
        self._lock = threading.Lock()
        try: seed_rules(conn)
        except sqlite3.Error: pass

    def _rule(self, name):
        r = self.conn.execute("SELECT * FROM alert_rules WHERE rule=?", (name,)).fetchone()
        if r is None: return False, DEFAULT_RULES.get(name, {}).get("params", {})
        try: p = json.loads(r["params_json"] or "{}")
        except ValueError: p = {}
        return bool(r["enabled"]), {**DEFAULT_RULES.get(name, {}).get("params", {}), **p}

    def _create(self, rule, severity, title, detail, key, created_at: int | None = None) -> bool:
        cur = self.conn.execute("INSERT OR IGNORE INTO alerts(rule,severity,title,detail_json,created_at,status,dedupe_key) "
                                "VALUES(?,?,?,?,?,'active',?)",
                                (rule, severity, title, json.dumps(detail), created_at or int(time.time() * 1000), key))
        if cur.rowcount:
            if self.bus: self.bus.publish("alert", {"rule": rule, "severity": severity, "title": title})
            if self.s.desktop_notifications:
                from .platform import get_platform
                get_platform().notify(title, severity=severity)
            return True
        return False

    def evaluate(self, now_ms: int | None = None) -> int:
        now = now_ms or int(time.time() * 1000)
        n = 0
        try:
          with self._lock:
            for fn in (self._limit_threshold, self._limit_hit, self._cost_spike, self._dominance, self._unpriced, self._ingest_err):
                n += fn(now)
        except sqlite3.Error as e:
            log.warning("alert evaluation failed: %s", e)
        return n

    def _limit_threshold(self, now):
        en, _ = self._rule("limit_threshold")
        if not en: return 0
        n = 0
        thr = sorted(self.s.alert_thresholds_pct)
        for w in ("five_hour", "seven_day", "spend_limit"):
            r = self.conn.execute("SELECT * FROM limit_snapshots WHERE window=? AND (resets_at IS NULL OR resets_at*1000>?) "
                                  "ORDER BY captured_at_ms DESC LIMIT 1", (w, now)).fetchone()
            if not r or r["used_pct"] is None: continue
            crossed = [t for t in thr if r["used_pct"] >= t]
            if crossed:
                t = crossed[-1]
                sev = "critical" if t >= 90 else "warning"
                n += self._create("limit_threshold", sev, f"{w.replace('_', '-')} limit at {r['used_pct']:.0f}% (>= {t:g}%)",
                                  {"window": w, "used_pct": r["used_pct"], "threshold": t, "resets_at": r["resets_at"]},
                                  f"limit:{w}:{r['resets_at']}:{t:g}")
        return n

    def _limit_hit(self, now):
        """One alert per (limit window, reset time) — not per rejected request; resolved once the window has reset."""
        en, p = self._rule("limit_hit")
        if not en: return 0
        n = 0
        for r in self.conn.execute("SELECT limit_type, resets_at, MIN(ts_ms) first_ts, MAX(ts_ms) last_ts, COUNT(*) c FROM limit_events "
                                   "WHERE ts_ms>? AND status='rejected' GROUP BY limit_type, resets_at",
                                   (now - int(p.get("lookback_hours", 24)) * HOUR,)):
            if r["resets_at"] and r["resets_at"] * 1000 <= now: continue
            n += self._create("limit_hit", "critical", f"Usage limit hit ({r['limit_type']}), {r['c']} request(s) rejected",
                              {"limit_type": r["limit_type"], "resets_at": r["resets_at"], "ts": r["first_ts"], "rejected": r["c"]},
                              f"hit:{r['limit_type']}:{r['resets_at']}")
        # auto-resolve every limit_hit alert whose window has reset
        for a in self.conn.execute("SELECT id, detail_json FROM alerts WHERE rule='limit_hit' AND status IN ('active','snoozed')").fetchall():
            try: ra = json.loads(a["detail_json"] or "{}").get("resets_at")
            except ValueError: ra = None
            if ra and ra * 1000 <= now:
                self.conn.execute("UPDATE alerts SET status='resolved' WHERE id=?", (a["id"],))
        return n

    def _cost_spike(self, now):
        en, p = self._rule("cost_spike")
        if not en: return 0
        cur_h = now // HOUR * HOUR
        last = cur_h - HOUR  # last completed hour
        cost = lambda a, b: self.conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM usage_hourly WHERE hour_ms>=? AND hour_ms<?", (a, b)).fetchone()[0]
        c_last = cost(last, cur_h)
        avg = cost(last - 24 * HOUR, last) / 24.0
        if avg > 0 and c_last > p.get("min_usd", 1.0) and c_last > self.s.spike_multiplier * avg:
            return self._create("cost_spike", "warning", f"Cost spike: ${c_last:.2f} in one hour ({c_last / avg:.1f}x the 24h average)",
                                {"hour_ms": last, "cost_usd": c_last, "avg_usd": avg}, f"spike:{last}")
        return 0

    def _dominance(self, now):
        en, p = self._rule("model_dominance")
        if not en: return 0
        rows = self.conn.execute("SELECT model, SUM(input+output+cache_read+cache_write_5m+cache_write_1h+cache_write_other) t, "
                                 "SUM(requests) r FROM usage_hourly WHERE hour_ms>=? GROUP BY model", (now - 24 * HOUR,)).fetchall()
        tot = sum(r["t"] or 0 for r in rows); req = sum(r["r"] or 0 for r in rows)
        if tot <= 0 or req < p.get("min_requests", 20): return 0
        top = max(rows, key=lambda r: r["t"] or 0)
        share = 100.0 * (top["t"] or 0) / tot
        if share >= self.s.model_dominance_pct:
            day = time.strftime("%Y-%m-%d", time.gmtime(now / 1000))
            return self._create("model_dominance", "info", f"{top['model']} accounts for {share:.0f}% of tokens in the last 24h",
                                {"model": top["model"], "share_pct": share}, f"dom:{top['model']}:{day}")
        return 0

    def _unpriced(self, now):
        en, _ = self._rule("unpriced_model")
        if not en: return 0
        n = 0
        for r in self.conn.execute("SELECT model, COUNT(*) c FROM usage_events WHERE cost_usd IS NULL GROUP BY model"):
            n += self._create("unpriced_model", "info", f"Model {r['model']} has no price; cost shown as unpriced",
                              {"model": r["model"], "requests": r["c"]}, f"unpriced:{r['model']}")
        return n

    def _ingest_err(self, now):
        en, _ = self._rule("ingest_error")
        if not en: return 0
        n = 0
        for r in self.conn.execute("SELECT id,path,error FROM ingest_files WHERE error IS NOT NULL"):
            name = r["path"].rsplit("/", 1)[-1]
            n += self._create("ingest_error", "warning", f"Could not read {name}", {"file": name, "error": r["error"]},
                              f"ingest:{r['id']}:{r['error'][:40]}")
        return n

    # ------------------------------------------------------------------ laptop / pipeline rules
    def _episode(self, rule, resource, active: bool, severity, title, detail, now) -> int:
        """Condition-based alert with dedupe + cooldown: one alert per episode; auto-resolved when the condition clears;
        a new episode for the same rule/resource is only raised after COOLDOWN_MS."""
        prefix = f"sys:{rule}:{resource}:"
        cur = self.conn.execute("SELECT id, status, created_at FROM alerts WHERE dedupe_key LIKE ? ORDER BY created_at DESC LIMIT 1",
                                (prefix + "%",)).fetchone()
        open_ = cur is not None and cur["status"] in ("active", "snoozed")
        if active:
            if open_: return 0
            if cur is not None and now - cur["created_at"] < COOLDOWN_MS: return 0
            return 1 if self._create(rule, severity, title, detail, f"{prefix}{now}", created_at=now) else 0
        if open_ and cur["status"] == "active":
            self.conn.execute("UPDATE alerts SET status='resolved' WHERE id=?", (cur["id"],))
            if self.bus: self.bus.publish("alert", {"id": cur["id"], "resolved": True})
        return 0

    def evaluate_system(self, mon, now_ms: int | None = None, ingest_state=None) -> int:
        now = now_ms or int(time.time() * 1000)
        n = 0
        try:
          with self._lock:
            def avg(metric, minutes):
                v, cnt = mon.window_avg(metric, int(minutes * 60))
                # require most of the window to be covered so a fresh start can't fire on 3 samples
                return v if cnt >= max(3, int(minutes * 60 / mon.interval * 0.8)) else None
            def rule(name):
                en, p = self._rule(name); return en, p
            en, p = rule("cpu_high")
            if en:
                v = avg("cpu", p["minutes"])
                if v is not None: n += self._episode("cpu_high", "cpu", v >= p["pct"], "warning",
                                                     f"CPU above {p['pct']:g}% for {p['minutes']:g} min (avg {v:.0f}%)", {"avg_pct": v}, now)
            en, p = rule("ram_high")
            if en:
                v = avg("mem_pct", p["minutes"])
                if v is not None: n += self._episode("ram_high", "ram", v >= p["pct"], "warning",
                                                     f"RAM in use {v:.0f}% (threshold {p['pct']:g}%)", {"avg_pct": v}, now)
            en, p = rule("swap_high")
            if en:
                v = avg("swap_pct", p["minutes"])
                if v is not None: n += self._episode("swap_high", "swap", v >= p["pct"], "warning",
                                                     f"Swap {v:.0f}% used (threshold {p['pct']:g}%)", {"avg_pct": v}, now)
            en, p = rule("cpu_temp_high")
            if en:
                v = avg("cpu_temp", p["minutes"])
                if v is not None: n += self._episode("cpu_temp_high", "cpu", v >= p["celsius"], "critical",
                                                     f"CPU temperature {v:.0f}\u00b0C for {p['minutes']:g} min (threshold {p['celsius']:g}\u00b0C)", {"avg_c": v}, now)
            en, p = rule("cpu_throttling")
            if en:
                v, cnt = mon.window_avg("throttle_pct", int(p["minutes"] * 60))
                if v is not None and cnt >= max(3, int(p["minutes"] * 60 / mon.interval * 0.8)):
                    n += self._episode("cpu_throttling", "cpu", v >= p["pct"], "warning",
                                       f"CPU thermally throttled {v:.0f}% of the time for {p['minutes']:g} min", {"avg_pct": v}, now)
            en, p = rule("gpu_temp_high")
            if en:
                v = avg("gpu_temp", p["minutes"])
                if v is not None: n += self._episode("gpu_temp_high", "gpu", v >= p["celsius"], "critical",
                                                     f"GPU temperature {v:.0f}\u00b0C (threshold {p['celsius']:g}\u00b0C)", {"avg_c": v}, now)
            en, p = rule("gpu_mem_high")
            if en:
                v = avg("gpu_mem_pct", p["minutes"])
                if v is not None: n += self._episode("gpu_mem_high", "gpu", v >= p["pct"], "warning",
                                                     f"GPU memory {v:.0f}% used (threshold {p['pct']:g}%)", {"avg_pct": v}, now)
            en, p = rule("net_high")
            if en:
                rx = avg("net_rx", p["minutes"]); tx = avg("net_tx", p["minutes"])
                if rx is not None and tx is not None:
                    mb = (rx + tx) / 1e6
                    n += self._episode("net_high", "net", mb >= p["mbytes_per_s"], "info",
                                       f"Network throughput {mb:.1f} MB/s for {p['minutes']:g} min", {"mbytes_per_s": mb}, now)
            en, p = rule("storage_high")
            if en:
                for m in (mon.storage or {}).get("mounts", []):
                    if m.get("percent") is None or m.get("loop"): continue
                    n += self._episode("storage_high", m["mountpoint"], m["percent"] >= p["pct"],
                                       "critical" if m["percent"] >= 95 else "warning",
                                       f"Storage {m['mountpoint']} is {m['percent']:.0f}% full ({(m['free'] or 0) / 1e9:.1f} GB free)",
                                       {"mountpoint": m["mountpoint"], "percent": m["percent"], "free": m["free"]}, now)
            en, p = rule("battery_low")
            b = getattr(mon, "battery", None) or {}
            if en and b.get("present") and b.get("percent") is not None:
                n += self._episode("battery_low", "battery", b["percent"] <= p["pct"] and b.get("status") == "Discharging", "warning",
                                   f"Battery at {b['percent']}% and discharging", {"percent": b["percent"]}, now)
            en, p = rule("token_spike")
            if en:
                tok = lambda a, b_: self.conn.execute(
                    "SELECT COALESCE(SUM(input+output+cache_write_5m+cache_write_1h+cache_write_other),0) FROM usage_events "
                    "WHERE ts_ms>=? AND ts_ms<?", (a, b_)).fetchone()[0]
                last = tok(now - HOUR, now); base = tok(now - 25 * HOUR, now - HOUR) / 24.0
                spike = base > 0 and last >= p["min_tokens"] and last > p["multiplier"] * base
                n += self._episode("token_spike", "tokens", spike, "warning",
                                   f"Unusual token use: {last / 1e6:.1f}M non-cached tokens in the last hour ({last / base if base else 0:.1f}x the 24h hourly average)",
                                   {"last_hour": last, "avg_hour": base}, now)
            en, p = rule("ingest_stalled")
            if en and ingest_state is not None:
                stalled, why = ingest_state()
                n += self._episode("ingest_stalled", "ingest", stalled, "critical", f"Usage ingestion has stopped: {why}", {"reason": why}, now)
        except sqlite3.Error as e:
            log.warning("system alert evaluation failed: %s", e)
        return n
