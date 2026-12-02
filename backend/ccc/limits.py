"""Usage limits: statusline snapshot ingestion + current-window evaluation. Percentages only; never tokens."""
from __future__ import annotations
import json, logging, os, sqlite3, time
from pathlib import Path

log = logging.getLogger("ccc.limits")
WINDOWS = ("five_hour", "seven_day", "spend_limit")
SETUP = ('Add to ~/.claude/settings.json (this tool never edits it for you): '
         '{"statusLine": {"type": "command", "command": "%s"}}. To keep an existing status line, set '
         'CCC_STATUSLINE_CHAIN="<your command>" in the environment.')


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def ingest_statusline(conn: sqlite3.Connection, sdir: Path) -> int:
    """Read data/statusline/*.jsonl incrementally (checkpointed). Returns inserted snapshot count."""
    n = 0
    if not sdir.is_dir(): return 0
    for f in sorted(sdir.glob("*.jsonl")):
        real = str(f)
        try:
            st = os.stat(real)
            conn.execute("INSERT OR IGNORE INTO ingest_files(path,kind) VALUES(?, 'statusline')", (real,))
            cp = conn.execute("SELECT * FROM ingest_files WHERE path=?", (real,)).fetchone()
            off = cp["offset"] or 0
            if cp["inode"] not in (None, st.st_ino) or st.st_size < off: off = 0
            if off == st.st_size and cp["inode"] == st.st_ino: continue
            conn.execute("BEGIN IMMEDIATE")
            try:
                with open(real, "rb") as fh:
                    fh.seek(off)
                    while True:
                        line = fh.readline()
                        if not line or not line.endswith(b"\n"): break
                        off += len(line)
                        n += _ingest_snapshot(conn, line)
                conn.execute('UPDATE ingest_files SET inode=?,size=?,"offset"=?,mtime_ns=?,last_ingested_at=?,error=NULL WHERE path=?',
                             (st.st_ino, st.st_size, off, st.st_mtime_ns, int(time.time() * 1000), real))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK"); raise
        except (OSError, sqlite3.Error) as e:
            log.warning("statusline ingest failed for %s: %s", f.name, e.__class__.__name__)
    return n


def _ingest_snapshot(conn, line: bytes) -> int:
    try:
        rec = json.loads(line)
    except ValueError:
        return 0
    if not isinstance(rec, dict): return 0
    rl = rec.get("rate_limits")
    ts = rec.get("captured_at_ms")
    if not isinstance(rl, dict) or not isinstance(ts, (int, float)): return 0
    n = 0
    for w in WINDOWS:
        d = rl.get(w)
        if not isinstance(d, dict): continue
        cur = conn.execute("INSERT OR IGNORE INTO limit_snapshots(captured_at_ms,window,used_pct,resets_at,used_usd,limit_usd,"
                           "period,session_id) VALUES(?,?,?,?,?,?,?,?)",
                           (int(ts), w, _num(d.get("used_percentage")), _num(d.get("resets_at")), _num(d.get("used_usd")),
                            _num(d.get("limit_usd")), d.get("period") if isinstance(d.get("period"), str) else None,
                            str(rec.get("session_id") or "")))
        n += cur.rowcount
    return n


def get_limits(conn: sqlite3.Connection, settings, now_ms: int | None = None, live_dir_exists=True) -> dict:
    now_ms = now_ms or int(time.time() * 1000)
    windows = []
    for w in WINDOWS:
        cur = conn.execute("SELECT * FROM limit_snapshots WHERE window=? AND (resets_at IS NULL OR resets_at*1000>?) "
                           "ORDER BY captured_at_ms DESC LIMIT 1", (w, now_ms)).fetchone()
        status = "current"
        if cur is None:
            cur = conn.execute("SELECT * FROM limit_snapshots WHERE window=? ORDER BY captured_at_ms DESC LIMIT 1", (w,)).fetchone()
            status = "expired"
        if cur is None:
            windows.append({"window": w, "status": "unavailable", "used_pct": None, "resets_at": None, "resets_at_ms": None,
                            "used_usd": None, "limit_usd": None, "period": None, "last_verified_at": None,
                            "source": "statusline", "accuracy": "unavailable",
                            "note": "No status line snapshot captured (opt-in; see setup_instructions)."})
            continue
        windows.append({"window": w, "status": status, "used_pct": cur["used_pct"], "resets_at": cur["resets_at"],
                        "resets_at_ms": int(cur["resets_at"] * 1000) if cur["resets_at"] is not None else None,
                        "used_usd": cur["used_usd"], "limit_usd": cur["limit_usd"], "period": cur["period"],
                        "last_verified_at": cur["captured_at_ms"], "source": "statusline",
                        "accuracy": "actual" if status == "current" else "unavailable",
                        "note": "Reported by Claude Code status line." if status == "current"
                                else "Window has reset since this value was captured; value is historical."})
    events = [{"ts": r["ts_ms"], "limit_type": r["limit_type"], "resets_at": r["resets_at"],
               "resets_at_ms": int(r["resets_at"] * 1000) if isinstance(r["resets_at"], (int, float)) else None,
               "status": r["status"], "overage_status": r["overage_status"], "session_id": r["session_id"]}
              for r in conn.execute("SELECT * FROM limit_events ORDER BY ts_ms DESC LIMIT 100")]
    configured = conn.execute("SELECT 1 FROM limit_snapshots LIMIT 1").fetchone() is not None
    script = str(settings.root / "scripts" / "ccc-statusline")
    na = lambda note: {"status": "unavailable", "note": note}
    return {"windows": windows, "limit_events": events,
            "api_rate_limits": na("Claude Code does not persist API rate-limit headers; not available."),
            "remaining_tokens": na("Anthropic publishes no token quota for subscriptions; only percentages exist."),
            "per_model_quota": na("Limits are shared across all models; no per-model quota exists."),
            "statusline_configured": configured, "setup_instructions": SETUP % script}
