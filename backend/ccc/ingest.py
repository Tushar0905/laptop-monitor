"""Incremental, checkpointed, deduplicating ingestion of transcript JSONL files (read-only)."""
from __future__ import annotations
import json, logging, os, sqlite3, threading, time
from dataclasses import dataclass, field
from pathlib import Path

from . import parser
from .db import open_db
from .pricing import Pricing, family_of

log = logging.getLogger("ccc.ingest")
HOUR = 3_600_000
NUM = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "cache_write_other", "thinking", "web_search")
EV_COLS = ("event_key", "ts_ms", "session_id", "agent_id", "is_sidechain", "project_id", "cwd", "git_branch", "model",
           "input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "cache_write_other", "thinking",
           "web_search", "web_fetch", "speed", "inference_geo", "service_tier", "cost_usd", "pricing_version",
           "source_file_id", "cc_version")
_INSERT_EV = (f"INSERT INTO usage_events({','.join(EV_COLS)}) VALUES({','.join('?' * len(EV_COLS))}) "
              "ON CONFLICT(event_key) DO NOTHING")
_HOURLY = ("INSERT INTO usage_hourly(hour_ms,model,project_id,input,output,cache_read,cache_write_5m,cache_write_1h,"
           "cache_write_other,thinking,web_search,requests,cost_usd,unpriced_requests) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
           "ON CONFLICT(hour_ms,model,project_id) DO UPDATE SET input=input+excluded.input,output=output+excluded.output,"
           "cache_read=cache_read+excluded.cache_read,cache_write_5m=cache_write_5m+excluded.cache_write_5m,"
           "cache_write_1h=cache_write_1h+excluded.cache_write_1h,cache_write_other=cache_write_other+excluded.cache_write_other,"
           "thinking=thinking+excluded.thinking,web_search=web_search+excluded.web_search,requests=requests+excluded.requests,"
           "cost_usd=cost_usd+excluded.cost_usd,unpriced_requests=unpriced_requests+excluded.unpriced_requests")
_SESS = ("INSERT INTO sessions(session_id,project_id,cwd,first_ts,last_ts,requests,subagent_requests,input,output,cache_read,"
         "cache_write,thinking,cost_usd,unpriced_requests) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
         "ON CONFLICT(session_id) DO UPDATE SET first_ts=min(COALESCE(first_ts,excluded.first_ts),excluded.first_ts),"
         "last_ts=max(COALESCE(last_ts,excluded.last_ts),excluded.last_ts),project_id=COALESCE(project_id,excluded.project_id),cwd=COALESCE(cwd,excluded.cwd),"
         "requests=requests+excluded.requests,subagent_requests=subagent_requests+excluded.subagent_requests,"
         "input=input+excluded.input,output=output+excluded.output,cache_read=cache_read+excluded.cache_read,"
         "cache_write=cache_write+excluded.cache_write,thinking=thinking+excluded.thinking,"
         "cost_usd=cost_usd+excluded.cost_usd,unpriced_requests=unpriced_requests+excluded.unpriced_requests")


def safe_transcript_path(projects_dir: Path, path) -> Path | None:
    """Return the resolved path iff it is a *.jsonl strictly inside projects_dir (symlink escapes rejected)."""
    try:
        root = Path(os.path.realpath(projects_dir))
        real = Path(os.path.realpath(path))
    except (OSError, ValueError):
        return None
    if real.suffix != ".jsonl": return None
    try:
        real.relative_to(root)
    except ValueError:
        return None
    return real


@dataclass
class FileResult:
    path: str = ""
    inserted: int = 0
    duplicates: int = 0
    malformed: int = 0
    revisions: int = 0
    error: str | None = None
    models: set = field(default_factory=set)
    last_ts: int | None = None
    skipped: bool = False

    def merge(self, o: "FileResult"):
        self.inserted += o.inserted; self.duplicates += o.duplicates; self.malformed += o.malformed
        self.revisions += o.revisions; self.models |= o.models
        if o.error and not o.skipped: self.error = o.error
        if o.last_ts and (self.last_ts is None or o.last_ts > self.last_ts): self.last_ts = o.last_ts


def event_rollup_rows(ev, sign: int):
    cost = ev["cost_usd"]
    h = ev["ts_ms"] // HOUR * HOUR
    hourly = (h, ev["model"], ev["project_id"] or "") + tuple(sign * ev[k] for k in NUM) + (
        sign, sign * (cost or 0.0), sign * (1 if cost is None else 0))
    cw = ev["cache_write_5m"] + ev["cache_write_1h"] + ev["cache_write_other"]
    sess = (ev["session_id"] or "", ev["project_id"], ev["cwd"], ev["ts_ms"], ev["ts_ms"], sign,
            sign * (1 if ev["is_sidechain"] else 0), sign * ev["input"], sign * ev["output"], sign * ev["cache_read"],
            sign * cw, sign * ev["thinking"], sign * (cost or 0.0), sign * (1 if cost is None else 0))
    return hourly, sess


class Ingestor:
    batch_lines = 20000
    batch_bytes = 32 * 1024 * 1024

    def __init__(self, settings, pricing: Pricing, on_inserted=None):
        self.s = settings
        self.pricing = pricing
        self.conn = open_db(settings.db_path)
        self.lock = threading.RLock()
        self.on_inserted = on_inserted
        self._fault = None  # test hook: callable invoked just before COMMIT
        self.backfill_state = {"done": False, "files_total": 0, "files_done": 0}
        self._store_pricing_version()

    # ---------- helpers
    def _store_pricing_version(self):
        try:
            self.conn.execute("INSERT OR IGNORE INTO pricing_versions VALUES(?,?,?,?)",
                              (self.pricing.version, self.pricing.data.get("source"), self.pricing.data.get("fetched_at"),
                               json.dumps(self.pricing.data)))
        except sqlite3.Error as e:
            log.warning("pricing version not stored: %s", e)

    def _kv(self, key, value):
        self.conn.execute("INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def retention_cutoff(self) -> int | None:
        d = self.s.retention_days
        if not d: return None
        return (int(time.time() * 1000) - d * 86_400_000) // HOUR * HOUR

    def discover(self) -> list[Path]:
        root = self.s.projects_dir
        out = []
        if not root.is_dir(): return out
        for dp, dns, fns in os.walk(root, followlinks=False):
            for fn in fns:
                if fn.endswith(".jsonl"):
                    p = safe_transcript_path(root, os.path.join(dp, fn))
                    if p is not None: out.append(p)
        return sorted(set(out))

    def _file_row(self, real: str):
        self.conn.execute("INSERT OR IGNORE INTO ingest_files(path) VALUES(?)", (real,))
        return self.conn.execute("SELECT * FROM ingest_files WHERE path=?", (real,)).fetchone()

    def _record_error(self, real: str, msg: str):
        try:
            self.conn.execute("INSERT OR IGNORE INTO ingest_files(path) VALUES(?)", (real,))
            self.conn.execute("UPDATE ingest_files SET error=?, last_ingested_at=? WHERE path=?",
                              (msg[:300], int(time.time() * 1000), real))
        except sqlite3.Error:
            pass

    # ---------- single file
    def ingest_file(self, path) -> FileResult:
        with self.lock:
            return self._ingest_file(path)

    def _ingest_file(self, path) -> FileResult:
        res = FileResult(path=str(path))
        real_p = safe_transcript_path(self.s.projects_dir, path)
        if real_p is None:
            res.error = "path outside allowed root"; res.skipped = True
            return res
        real = str(real_p)
        try:
            st = os.stat(real)
        except FileNotFoundError:
            self.conn.execute("UPDATE ingest_files SET missing=1 WHERE path=?", (real,))
            res.skipped = True
            return res
        except OSError as e:
            self._record_error(real, f"stat failed: {e.__class__.__name__}")
            res.error = str(e); return res
        rel = real_p.relative_to(Path(os.path.realpath(self.s.projects_dir))).parts
        project = rel[0] if len(rel) > 1 else "_root"
        is_sub = 1 if "subagents" in rel else 0
        cp = self._file_row(real)
        offset = cp["offset"] or 0
        fresh = False
        if cp["inode"] is not None and (cp["inode"] != st.st_ino or st.st_size < offset):
            offset = 0; fresh = True  # replaced/truncated: re-read; dedup keeps this safe
        try:
            f = open(real, "rb")
        except OSError as e:
            self._record_error(real, f"open failed: {e.__class__.__name__}: {e.strerror}")
            res.error = f"{e.__class__.__name__}: {e.strerror}"
            return res
        cutoff = self.retention_cutoff()
        try:
            f.seek(offset)
            while True:
                eof = self._batch(f, cp["id"], real, project, is_sub, st, offset, fresh, cutoff, res)
                offset = self._last_offset
                fresh = False
                if eof: break
            res.error = None
        except Exception as e:  # rolled back inside _batch
            msg = f"{e.__class__.__name__}: {e}"
            log.warning("ingest failed for %s: %s", Path(real).name, msg)
            self._record_error(real, msg)
            res.error = msg
        finally:
            f.close()
        if res.inserted:
            try: self._kv("last_ingest_at", int(time.time() * 1000))
            except sqlite3.Error: pass
            if self.on_inserted:
                try: self.on_inserted(res)
                except Exception: log.exception("on_inserted failed")
        return res

    def _batch(self, f, fid, real, project, is_sub, st, offset, fresh, cutoff, res: FileResult) -> bool:
        """Process one transaction worth of lines. Returns True at EOF / partial line."""
        c = self.conn
        ins = dup = mal = rev = 0
        models: dict[str, list[int]] = {}
        touched_sessions: set[str] = set()
        proj_cwd = None
        proj_ts = [None, None]
        titles: dict[str, str] = {}
        last_ts = None
        lines = nbytes = 0
        eof = False
        new_offset = offset
        try:
            c.execute("BEGIN IMMEDIATE")
            if fresh:
                c.execute("UPDATE ingest_files SET malformed_lines=0, events_inserted=0, duplicates=0 WHERE id=?", (fid,))
            while lines < self.batch_lines and nbytes < self.batch_bytes:
                line = f.readline()
                if not line:
                    eof = True; break
                if not line.endswith(b"\n"):
                    eof = True; break  # partial trailing line: leave for next time
                new_offset += len(line); nbytes += len(line); lines += 1
                for kind, d in parser.parse_line(line):
                    if kind == "malformed": mal += 1
                    elif kind == "usage":
                        if cutoff is not None and d["ts_ms"] < cutoff: continue
                        d["project_id"] = project
                        if is_sub: d["is_sidechain"] = 1
                        r = self._insert_event(d, fid)
                        if r == 1:
                            ins += 1; last_ts = max(last_ts or 0, d["ts_ms"])
                            m = models.setdefault(d["model"], [d["ts_ms"], d["ts_ms"]])
                            m[0] = min(m[0], d["ts_ms"]); m[1] = max(m[1], d["ts_ms"])
                            touched_sessions.add(d["session_id"] or "")
                            proj_ts[0] = d["ts_ms"] if proj_ts[0] is None else min(proj_ts[0], d["ts_ms"])
                            proj_ts[1] = d["ts_ms"] if proj_ts[1] is None else max(proj_ts[1], d["ts_ms"])
                            if proj_cwd is None and not d["is_sidechain"] and d["cwd"]: proj_cwd = d["cwd"]
                        else:
                            dup += 1
                            if r == 2: rev += 1
                    elif kind == "limit":
                        if d["ts_ms"] is not None:
                            c.execute("INSERT OR IGNORE INTO limit_events(event_key,ts_ms,limit_type,resets_at,status,"
                                      "overage_status,session_id,source_file_id) VALUES(?,?,?,?,?,?,?,?)",
                                      (d["event_key"], d["ts_ms"], d["limit_type"], d["resets_at"], d["status"],
                                       d["overage_status"], d["session_id"], fid))
                    elif kind == "cost_state":
                        self._upsert_cost_state(d, fid, st)
                    elif kind == "title" and self.s.collect_session_titles:
                        titles[d["session_id"]] = d["title"]
            self._finish_batch(project, proj_cwd, proj_ts, models, touched_sessions, titles)
            c.execute("UPDATE ingest_files SET project_id=?, is_subagent=?, inode=?, size=?, \"offset\"=?, mtime_ns=?, "
                      "last_ingested_at=?, error=NULL, missing=0, malformed_lines=malformed_lines+?, "
                      "events_inserted=events_inserted+?, duplicates=duplicates+? WHERE id=?",
                      (project, is_sub, st.st_ino, st.st_size, new_offset, st.st_mtime_ns, int(time.time() * 1000),
                       mal, ins, dup, fid))
            if self._fault: self._fault()
            c.execute("COMMIT")
        except BaseException:
            try: c.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
        self._last_offset = new_offset
        res.inserted += ins; res.duplicates += dup; res.malformed += mal; res.revisions += rev
        res.models |= set(models)
        if last_ts and (res.last_ts is None or last_ts > res.last_ts): res.last_ts = last_ts
        return eof

    _last_offset = 0

    def _insert_event(self, d: dict, fid: int) -> int:
        """1 = inserted, 0 = duplicate, 2 = duplicate that revised stored usage."""
        c = self.conn
        d["cost_usd"] = self.pricing.cost_for(d, d["model"], d["ts_ms"])
        d["pricing_version"] = self.pricing.version
        d["source_file_id"] = fid
        cur = c.execute(_INSERT_EV, tuple(d[k] for k in EV_COLS))
        if cur.rowcount == 1:
            h, s = event_rollup_rows(d, 1)
            c.execute(_HOURLY, h)
            if d["session_id"]: c.execute(_SESS, s)
            return 1
        old = c.execute("SELECT * FROM usage_events WHERE event_key=?", (d["event_key"],)).fetchone()
        if old is not None and d["output"] > old["output"]:
            oh, os_ = event_rollup_rows(dict(old), -1)
            c.execute(_HOURLY, oh)
            if old["session_id"]: c.execute(_SESS, os_)
            sets = ",".join(f"{k}=?" for k in NUM + ("cost_usd", "pricing_version"))
            c.execute(f"UPDATE usage_events SET {sets}, usage_revisions=usage_revisions+1 WHERE event_key=?",
                      tuple(d[k] for k in NUM) + (d["cost_usd"], d["pricing_version"], d["event_key"]))
            nh, ns = event_rollup_rows({**dict(old), **{k: d[k] for k in NUM}, "cost_usd": d["cost_usd"]}, 1)
            c.execute(_HOURLY, nh)
            if old["session_id"]: c.execute(_SESS, ns)
            return 2
        return 0

    def _upsert_cost_state(self, d, fid, st):
        c = self.conn
        old = c.execute("SELECT ts_ms,total_cost_usd FROM cost_state WHERE session_id=?", (d["session_id"],)).fetchone()
        if old is not None:
            if d["ts_ms"] is not None and old["ts_ms"] is not None:
                if d["ts_ms"] < old["ts_ms"]: return
            elif d["total_cost_usd"] < (old["total_cost_usd"] or 0): return  # no timestamps: cost is monotone
        c.execute("INSERT INTO cost_state(session_id,observed_ms,ts_ms,total_cost_usd,model_usage_json,source_file_id) "
                  "VALUES(?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET observed_ms=excluded.observed_ms,"
                  "ts_ms=excluded.ts_ms,total_cost_usd=excluded.total_cost_usd,model_usage_json=excluded.model_usage_json,"
                  "source_file_id=excluded.source_file_id",
                  (d["session_id"], d["ts_ms"] or st.st_mtime_ns // 1_000_000, d["ts_ms"], d["total_cost_usd"],
                   json.dumps(d["model_usage"]), fid))

    def _finish_batch(self, project, cwd, proj_ts, models, sessions, titles):
        c = self.conn
        if proj_ts[0] is not None:
            name = os.path.basename(cwd.rstrip("/")) if cwd else project
            c.execute("INSERT INTO projects(id,name,display_path,first_seen,last_seen) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(id) DO UPDATE SET first_seen=min(first_seen,excluded.first_seen),"
                      "last_seen=max(last_seen,excluded.last_seen),"
                      "name=CASE WHEN display_path IS NULL AND excluded.display_path IS NOT NULL THEN excluded.name ELSE name END,"
                      "display_path=COALESCE(display_path,excluded.display_path)",
                      (project, name, cwd, proj_ts[0], proj_ts[1]))
        for m, (a, b) in models.items():
            c.execute("INSERT INTO models VALUES(?,?,?,?,?) ON CONFLICT(model_id) DO UPDATE SET "
                      "first_seen=min(first_seen,excluded.first_seen),last_seen=max(last_seen,excluded.last_seen)",
                      (m, family_of(m), self.pricing.display_name(m), a, b))
        for sid in sessions:
            if not sid: continue
            rows = c.execute("SELECT model,count(*) n FROM usage_events WHERE session_id=? GROUP BY model", (sid,)).fetchall()
            c.execute("UPDATE sessions SET models_json=? WHERE session_id=?", (json.dumps({r[0]: r[1] for r in rows}), sid))
        for sid, t in titles.items():
            c.execute("UPDATE sessions SET title=? WHERE session_id=?", (t, sid))
            if c.execute("SELECT changes()").fetchone()[0] == 0:
                c.execute("INSERT OR IGNORE INTO sessions(session_id,title) VALUES(?,?)", (sid, t))

    # ---------- whole-tree operations
    def needs_ingest(self, p: Path) -> bool:
        cp = self.conn.execute("SELECT * FROM ingest_files WHERE path=?", (str(p),)).fetchone()
        if cp is None or cp["inode"] is None or cp["error"]: return True
        try: st = os.stat(p)
        except OSError: return False
        return (st.st_size, st.st_mtime_ns, st.st_ino) != (cp["size"], cp["mtime_ns"], cp["inode"]) or bool(cp["missing"])

    def mark_missing(self, present: set[str]):
        with self.lock:
            for r in self.conn.execute("SELECT id,path FROM ingest_files WHERE kind='transcript' AND missing=0").fetchall():
                if r["path"] not in present and not os.path.exists(r["path"]):
                    self.conn.execute("UPDATE ingest_files SET missing=1 WHERE id=?", (r["id"],))

    def scan(self, force: bool = False, progress=None) -> FileResult:
        """Ingest every new/changed file. Used by sweep, backfill and the CLI."""
        total = FileResult()
        started = int(time.time() * 1000)
        files = self.discover()
        if progress: progress(0, len(files))
        todo = [p for p in files if force or self.needs_ingest(p)]
        n = 0
        err = None
        for i, p in enumerate(files):
            if p in todo:
                r = self.ingest_file(p)
                total.merge(r); n += 1
                if r.error and not r.skipped: err = r.error
            if progress: progress(i + 1, len(files))
        self.mark_missing({str(p) for p in files})
        if n:
            try:
                self.prune()
                self.conn.execute("INSERT INTO ingest_runs(started_at,finished_at,files,inserted,duplicates,malformed,error)"
                                  " VALUES(?,?,?,?,?,?,?)", (started, int(time.time() * 1000), n, total.inserted,
                                                              total.duplicates, total.malformed, err))
            except sqlite3.Error as e:
                log.warning("run bookkeeping failed: %s", e)
        return total

    def backfill(self):
        st = self.backfill_state
        st["done"] = False
        def prog(done, total):
            st["files_done"], st["files_total"] = done, total
        try:
            r = self.scan(progress=prog)
        finally:
            st["done"] = True
        return r

    def prune(self):
        cutoff = self.retention_cutoff()
        if cutoff is None: return
        with self.lock:
            self.conn.execute("DELETE FROM usage_events WHERE ts_ms < ?", (cutoff,))
            self._kv("pruned_before_ms", cutoff)

    def close(self):
        try: self.conn.close()
        except Exception: pass


# ---------- verification / rebuild
_ROLL_SQL = ("SELECT (ts_ms/3600000)*3600000 AS hour_ms, model, COALESCE(project_id,'') AS project_id, "
             "SUM(input) input,SUM(output) output,SUM(cache_read) cache_read,SUM(cache_write_5m) cache_write_5m,"
             "SUM(cache_write_1h) cache_write_1h,SUM(cache_write_other) cache_write_other,SUM(thinking) thinking,"
             "SUM(web_search) web_search,COUNT(*) requests,SUM(COALESCE(cost_usd,0)) cost_usd,"
             "SUM(cost_usd IS NULL) unpriced_requests FROM usage_events {where} GROUP BY 1,2,3")
_SESS_SQL = ("SELECT session_id, MIN(ts_ms) first_ts, MAX(ts_ms) last_ts, COUNT(*) requests, SUM(is_sidechain) subagent_requests,"
             "SUM(input) input,SUM(output) output,SUM(cache_read) cache_read,"
             "SUM(cache_write_5m+cache_write_1h+cache_write_other) cache_write,SUM(thinking) thinking,"
             "SUM(COALESCE(cost_usd,0)) cost_usd, SUM(cost_usd IS NULL) unpriced_requests FROM usage_events "
             "WHERE session_id IS NOT NULL AND session_id<>'' GROUP BY session_id")


def rebuild_rollups(conn: sqlite3.Connection):
    """Recompute usage_hourly and session aggregates from usage_events (one transaction)."""
    cut = conn.execute("SELECT value FROM kv WHERE key='pruned_before_ms'").fetchone()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if cut:  # keep rollups for already-pruned hours
            conn.execute("DELETE FROM usage_hourly WHERE hour_ms >= ?", (int(cut[0]),))
        else:
            conn.execute("DELETE FROM usage_hourly")
        for r in conn.execute(_ROLL_SQL.format(where="")).fetchall():
            conn.execute("INSERT INTO usage_hourly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tuple(r))
        if not cut:  # with retention pruning, session aggregates are kept as-is (events are partial)
            titles = {r[0]: r[1] for r in conn.execute("SELECT session_id,title FROM sessions WHERE title IS NOT NULL")}
            meta = {r[0]: (r[1], r[2]) for r in conn.execute(
                "SELECT session_id, project_id, cwd FROM usage_events WHERE id IN (SELECT MIN(id) FROM usage_events GROUP BY session_id)")}
            conn.execute("DELETE FROM sessions")
            for r in conn.execute(_SESS_SQL).fetchall():
                sid = r["session_id"]
                models = {m: n for m, n in conn.execute(
                    "SELECT model,count(*) FROM usage_events WHERE session_id=? GROUP BY model", (sid,))}
                pm = meta.get(sid, (None, None))
                conn.execute("INSERT OR REPLACE INTO sessions(session_id,project_id,cwd,title,first_ts,last_ts,requests,"
                             "subagent_requests,input,output,cache_read,cache_write,thinking,cost_usd,unpriced_requests,models_json)"
                             " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (sid, pm[0], pm[1], titles.get(sid), r["first_ts"], r["last_ts"], r["requests"],
                              r["subagent_requests"], r["input"], r["output"], r["cache_read"], r["cache_write"], r["thinking"],
                              r["cost_usd"], r["unpriced_requests"], json.dumps(models)))
            for sid, t in titles.items():
                conn.execute("INSERT OR IGNORE INTO sessions(session_id,title) VALUES(?,?)", (sid, t))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK"); raise


def verify(conn: sqlite3.Connection, tol: float = 1e-6) -> list[str]:
    """Compare stored rollups with a fresh aggregation of events. Returns list of mismatch descriptions."""
    problems = []
    cut = conn.execute("SELECT value FROM kv WHERE key='pruned_before_ms'").fetchone()
    cutv = int(cut[0]) if cut else None
    fresh = {(r["hour_ms"], r["model"], r["project_id"]): dict(r) for r in conn.execute(_ROLL_SQL.format(where=""))}
    stored = {(r["hour_ms"], r["model"], r["project_id"]): dict(r) for r in conn.execute(
        "SELECT * FROM usage_hourly" + (" WHERE hour_ms >= %d" % cutv if cutv is not None else ""))}
    for k in fresh.keys() | stored.keys():
        a, b = fresh.get(k), stored.get(k)
        if a is None or b is None:
            problems.append(f"hourly {k}: {'missing rollup' if b is None else 'rollup without events'}"); continue
        for col, v in a.items():
            if isinstance(v, float) or col == "cost_usd":
                if abs((v or 0) - (b[col] or 0)) > tol: problems.append(f"hourly {k} {col}: events={v} rollup={b[col]}")
            elif (v or 0) != (b[col] or 0):
                problems.append(f"hourly {k} {col}: events={v} rollup={b[col]}")
    if cutv is not None:  # pruned: session aggregates intentionally outlive raw events
        return problems
    sfresh = {r["session_id"]: dict(r) for r in conn.execute(_SESS_SQL)}
    sstored = {r["session_id"]: dict(r) for r in conn.execute("SELECT * FROM sessions WHERE requests>0")}
    for k in sfresh.keys() | sstored.keys():
        a, b = sfresh.get(k), sstored.get(k)
        if a is None or b is None:
            if cutv is None: problems.append(f"session {k}: {'missing' if b is None else 'no events'}")
            continue
        for col, v in a.items():
            if col == "session_id": continue
            if col == "cost_usd":
                if abs((v or 0) - (b[col] or 0)) > tol: problems.append(f"session {k} {col}: events={v} rollup={b[col]}")
            elif (v or 0) != (b[col] or 0):
                problems.append(f"session {k} {col}: events={v} rollup={b[col]}")
    return problems


def reprice(conn: sqlite3.Connection, pricing: Pricing) -> int:
    """Recompute every event's cost with the current pricing, then rebuild rollups."""
    rows = conn.execute("SELECT id,model,input,output,cache_read,cache_write_5m,cache_write_1h,cache_write_other,web_search,"
                        "speed,inference_geo,ts_ms FROM usage_events").fetchall()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for r in rows:
            conn.execute("UPDATE usage_events SET cost_usd=?, pricing_version=? WHERE id=?",
                         (pricing.cost_for(dict(r), r["model"], r["ts_ms"]), pricing.version, r["id"]))
        conn.execute("INSERT OR IGNORE INTO pricing_versions VALUES(?,?,?,?)",
                     (pricing.version, pricing.data.get("source"), pricing.data.get("fetched_at"), json.dumps(pricing.data)))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK"); raise
    rebuild_rollups(conn)
    return len(rows)
