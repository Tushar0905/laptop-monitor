"""All read queries for the API. Aggregation is done over events (exact, timezone-correct); hourly rollups
supply history for hours whose raw events were pruned by retention."""
from __future__ import annotations
import calendar, csv, io, json, os, re, sqlite3, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import display_path
from .pricing import Pricing, family_of, normalize_model
from . import limits as limits_mod

HOUR = 3_600_000
DAY = 86_400_000
METRICS = ("input", "output", "cache_read", "cache_write", "thinking", "total", "fresh_total", "requests", "cost_usd")
SRC_T = {"source": "transcripts", "accuracy": "actual"}
SRC_C = {"source": "computed", "accuracy": "estimate"}


class BadRequest(ValueError): pass
class NotFound(KeyError): pass


# ---------------------------------------------------------------- time helpers
def parse_when(v, tz: ZoneInfo, end: bool = False) -> int:
    if v is None or v == "": raise BadRequest("empty time")
    s = str(v).strip()
    if re.fullmatch(r"\d{10,13}", s):
        n = int(s); return n * 1000 if len(s) <= 10 else n
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            d = datetime.strptime(s, "%Y-%m-%d") + (timedelta(days=1) if end else timedelta(0))
            return int(d.replace(tzinfo=tz).timestamp() * 1000)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=tz)
        return int(dt.timestamp() * 1000)
    except ValueError:
        raise BadRequest(f"invalid time {v!r}")


def resolve_range(frm, to, tz, now_ms=None, days=7) -> tuple[int, int]:
    now = now_ms or int(time.time() * 1000)
    t1 = parse_when(to, tz, end=True) if to not in (None, "") else now + 1
    t0 = parse_when(frm, tz) if frm not in (None, "") else t1 - days * DAY
    if t0 >= t1: raise BadRequest("'from' must be before 'to'")
    return t0, t1


def loc(ts_ms: int, tz) -> datetime:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz)


def to_ms(naive: datetime, tz) -> int:
    return int(naive.replace(tzinfo=tz).timestamp() * 1000)


def bstart(n: datetime, bucket: str) -> datetime:
    if bucket == "hour": return n.replace(minute=0, second=0, microsecond=0)
    d = n.replace(hour=0, minute=0, second=0, microsecond=0)
    if bucket == "day": return d
    if bucket == "week": return d - timedelta(days=d.weekday())
    if bucket == "month": return d.replace(day=1)
    raise BadRequest("bucket must be hour|day|week|month")


def bnext(n: datetime, bucket: str) -> datetime:
    if bucket == "hour": return n + timedelta(hours=1)
    if bucket == "day": return n + timedelta(days=1)
    if bucket == "week": return n + timedelta(days=7)
    y, m = (n.year + (n.month // 12), n.month % 12 + 1)
    return n.replace(year=y, month=m, day=1)


def iso(ts, tz):
    return None if ts is None else loc(ts, tz).isoformat()


# ---------------------------------------------------------------- aggregation
class Agg:
    __slots__ = ("input", "output", "cache_read", "cw5", "cw1", "cwo", "thinking", "requests", "cost", "unpriced", "sessions", "last")

    def __init__(self):
        self.input = self.output = self.cache_read = self.cw5 = self.cw1 = self.cwo = self.thinking = 0
        self.requests = self.unpriced = 0
        self.cost = 0.0
        self.sessions = set()
        self.last = 0

    def add(self, f):
        # f: (ts, model, project, session, input, output, cr, cw5, cw1, cwo, thinking, cost, requests, unpriced)
        self.input += f[4]; self.output += f[5]; self.cache_read += f[6]
        self.cw5 += f[7]; self.cw1 += f[8]; self.cwo += f[9]; self.thinking += f[10]
        self.cost += f[11] or 0.0; self.requests += f[12]; self.unpriced += f[13]
        if f[3]: self.sessions.add(f[3])
        if f[0] > self.last: self.last = f[0]

    @property
    def cache_write(self): return self.cw5 + self.cw1 + self.cwo
    @property
    def total(self): return self.input + self.output + self.cache_read + self.cache_write
    @property
    def fresh_total(self): return self.input + self.output + self.cache_write

    def totals(self) -> dict:
        return {"input": self.input, "output": self.output, "cache_read": self.cache_read,
                "cache_write": self.cache_write, "thinking": self.thinking, "total": self.total,
                "fresh_total": self.fresh_total, "requests": self.requests, "sessions": len(self.sessions),
                "cost_usd": round(self.cost, 6), "unpriced_requests": self.unpriced}

    def point(self) -> dict:
        return {"input": self.input, "output": self.output, "cache_read": self.cache_read, "cache_write": self.cache_write,
                "thinking": self.thinking, "total": self.total, "cost_usd": round(self.cost, 6), "requests": self.requests}

    def metric(self, name):
        return {"tokens": self.total, "cost": self.cost, "requests": self.requests}.get(name, self.total)


def trend(facts, tz, t0, t1, bucket="day", maxn=30, key=None):
    """[{t, v}] total tokens per bucket (zero-filled, at most maxn most recent buckets)."""
    agg = {}
    for f in facts:
        k = bstart(loc(f[0], tz).replace(tzinfo=None), bucket)
        agg[k] = agg.get(k, 0) + (f[4] + f[5] + f[6] + f[7] + f[8] + f[9])
    pts = []
    cur, end = bstart(loc(t0, tz).replace(tzinfo=None), bucket), loc(t1 - 1, tz).replace(tzinfo=None)
    while cur <= end:
        pts.append({"t": to_ms(cur, tz), "v": agg.get(cur, 0)})
        cur = bnext(cur, bucket)
    return pts[-maxn:]


# ---------------------------------------------------------------- the query layer
class Queries:
    def __init__(self, conn: sqlite3.Connection, settings, pricing: Pricing, live=None):
        self.c, self.s, self.pricing, self.live = conn, settings, pricing, live

    # ---- facts
    def facts(self, t0, t1, models=None, project=None, session=None) -> list[tuple]:
        w, a = ["ts_ms>=?", "ts_ms<?"], [t0, t1]
        if models: w.append(f"model IN ({','.join('?' * len(models))})"); a += models
        if project: w.append("project_id=?"); a.append(project)
        if session: w.append("session_id=?"); a.append(session)
        out = [(r[0], r[1], r[2] or "", r[3] or "", r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11], 1, 1 if r[11] is None else 0)
               for r in self.c.execute(
                   "SELECT ts_ms,model,project_id,session_id,input,output,cache_read,cache_write_5m,cache_write_1h,"
                   "cache_write_other,thinking,cost_usd FROM usage_events WHERE " + " AND ".join(w), a)]
        pb = self.c.execute("SELECT value FROM kv WHERE key='pruned_before_ms'").fetchone()
        if pb and not session:
            cut = int(pb[0])
            w2, a2 = ["hour_ms>=?", "hour_ms<?", "hour_ms<?"], [t0 // HOUR * HOUR, t1, cut]
            if models: w2.append(f"model IN ({','.join('?' * len(models))})"); a2 += models
            if project: w2.append("project_id=?"); a2.append(project)
            for r in self.c.execute("SELECT * FROM usage_hourly WHERE " + " AND ".join(w2), a2):
                out.append((r["hour_ms"], r["model"], r["project_id"], "", r["input"], r["output"], r["cache_read"],
                            r["cache_write_5m"], r["cache_write_1h"], r["cache_write_other"], r["thinking"],
                            r["cost_usd"], r["requests"], r["unpriced_requests"]))
        return out

    def agg(self, facts) -> Agg:
        a = Agg()
        for f in facts: a.add(f)
        return a

    def group(self, facts, idx) -> dict:
        g: dict = {}
        for f in facts:
            g.setdefault(f[idx], Agg()).add(f)
        return g

    def project_names(self) -> dict:
        out = {}
        for r in self.c.execute("SELECT id,name,display_path FROM projects"):
            out[r["id"]] = {"name": r["name"] or self._decode(r["id"]), "display_path": display_path(r["display_path"]) or self._decode(r["id"])}
        return out

    @staticmethod
    def _decode(key): return key.replace("-", "/") if key.startswith("-") else key

    def pname(self, names, pid):
        return (names.get(pid) or {"name": self._decode(pid) or "(unknown)"})["name"]

    # ---- health
    def health(self, extra_sources=(), backfill=None, watcher=None, claude_ok=True) -> dict:
        c = self.c
        kv = lambda k: (c.execute("SELECT value FROM kv WHERE key=?", (k,)).fetchone() or [None])[0]
        last_event = c.execute("SELECT MAX(ts_ms) FROM usage_events").fetchone()[0]
        n_err = c.execute("SELECT COUNT(*) FROM ingest_files WHERE error IS NOT NULL").fetchone()[0]
        now = int(time.time() * 1000)
        proj_ok = self.s.projects_dir.is_dir()
        tr = {"id": "transcripts", "name": "Session transcripts (projects/*.jsonl)",
              "status": "unavailable" if not proj_ok else ("error" if n_err else "ok"),
              "detail": ("Claude directory not found: %s" % display_path(str(self.s.projects_dir)) if not proj_ok else
                         (f"{n_err} file(s) could not be read" if n_err else "Reading transcripts read-only")),
              "last_seen": last_event}
        if proj_ok and not n_err and last_event and now - last_event > 7 * DAY:
            tr["status"], tr["detail"] = "stale", "No new usage in the last 7 days"
        sub = c.execute("SELECT COUNT(*), MAX(ts_ms) FROM usage_events WHERE is_sidechain=1").fetchone()
        cs = c.execute("SELECT COUNT(*), MAX(observed_ms) FROM cost_state").fetchone()
        le = c.execute("SELECT COUNT(*), MAX(ts_ms) FROM limit_events").fetchone()
        sn = c.execute("SELECT MAX(captured_at_ms) FROM limit_snapshots").fetchone()[0]
        sess_ok = self.s.sessions_dir.is_dir()
        sources = [tr,
            {"id": "subagents", "name": "Sub-agent transcripts", "status": "ok" if sub[0] else ("unavailable" if not proj_ok else "ok"),
             "detail": f"{sub[0]} sub-agent requests", "last_seen": sub[1]},
            {"id": "cost_state", "name": "Claude Code cost-state snapshots", "status": "ok" if cs[0] else "unavailable",
             "detail": f"{cs[0]} sessions with snapshots", "last_seen": cs[1]},
            {"id": "quota_events", "name": "Limit-hit events", "status": "ok" if proj_ok else "unavailable",
             "detail": f"{le[0]} limit events recorded", "last_seen": le[1]},
            {"id": "statusline", "name": "Status line rate limits", "status": "not_configured" if sn is None else
             ("stale" if now - sn > 86400000 else "ok"),
             "detail": "Status line capture not configured" if sn is None else "Snapshots captured", "last_seen": sn},
            {"id": "live_sessions", "name": "Live session registry", "status": "ok" if sess_ok else "unavailable",
             "detail": "sessions/*.json" if sess_ok else "sessions directory not found", "last_seen": None},
            {"id": "pricing", "name": "Pricing table", "status": "ok", "detail": f"version {self.pricing.version}", "last_seen": None},
            *extra_sources]
        claude_on = self.s.claude_module
        if not claude_on:       # optional Claude module is off on this machine: it is not a health problem
            sources = [x for x in sources if x["id"] in ("pricing",) or x in list(extra_sources)]
            sources = [x for x in sources if x["id"] != "pricing"]
        status = "ok" if (proj_ok or not claude_on) else "degraded"
        from . import __version__
        return {"status": status, "modules": {"claude": claude_on}, "version": __version__, "db_path": display_path(str(self.s.db_path)),
                "backfill": backfill or {"done": True, "files_total": 0, "files_done": 0},
                "last_ingest_at": int(kv("last_ingest_at")) if kv("last_ingest_at") else None, "last_event_at": last_event,
                "watcher": watcher or {"running": False, "mode": "stopped"}, "sources": sources,
                "timezone": self.s.tz_name}

    # ---- overview
    def overview(self, t0, t1, models, project, tz) -> dict:
        span = t1 - t0
        cur = self.facts(t0, t1, models, project)
        prev = self.facts(t0 - span, t0, models, project)
        tot, ptot = self.agg(cur), self.agg(prev)
        n = 24; step = span / n
        buckets = [Agg() for _ in range(n)]
        for f in cur:
            buckets[min(n - 1, int((f[0] - t0) / step))].add(f)
        spark = {m: [{"t": int(t0 + i * step), "v": (b.totals()[m])} for i, b in enumerate(buckets)]
                 for m in ("total", "input", "output", "cache_read", "cache_write", "thinking", "requests", "cost_usd")}
        now = int(time.time() * 1000)
        day0 = to_ms(bstart(loc(now, tz).replace(tzinfo=None), "day"), tz)
        today = self.agg(self.facts(day0, now + 1, models, project)).totals()
        by_model = self.group(cur, 1)
        top = None
        if by_model:
            m, a = max(by_model.items(), key=lambda kv: kv[1].total)
            top = {"model": m, "display_name": self.pricing.display_name(m), "total": a.total,
                   "share_pct": round(100.0 * a.total / tot.total, 2) if tot.total else 0}
        lim = limits_mod.get_limits(self.c, self.s)
        summ = {w["window"]: {k: w.get(k) for k in ("status", "used_pct", "resets_at", "resets_at_ms", "last_verified_at", "source", "accuracy", "note")}
                for w in lim["windows"]}
        summ["last_limit_event"] = lim["limit_events"][0] if lim["limit_events"] else None
        return {"range": {"from": t0, "to": t1, "from_iso": iso(t0, tz), "to_iso": iso(t1, tz)},
                "previous_range": {"from": t0 - span, "to": t0},
                "totals": tot.totals(), "previous_totals": ptot.totals(), "sparklines": spark,
                "active_sessions": len(self.live.sessions) if self.live else 0, "today": today, "top_model": top,
                "limits_summary": summ,
                "metrics": {"tokens": {"value": tot.total, **SRC_T, "note": "Per-response usage reported by the API; deduplicated by message id."},
                            "cost_usd": {"value": round(tot.cost, 6), **SRC_C, "note": "API list-price estimate; subscriptions are not billed per token."}},
                "notes": {"fresh_total": "input + output + cache writes (everything except cache reads)",
                          "background": "Background requests not written to transcripts are not included; see /api/reconciliation."}}

    # ---- timeseries
    def timeseries(self, t0, t1, bucket, group, metric, models, project, tz) -> dict:
        if bucket not in ("hour", "day", "week", "month"): raise BadRequest("bucket must be hour|day|week|month")
        if group not in ("model", "project", "none"): raise BadRequest("group must be model|project|none")
        facts = self.facts(t0, t1, models, project)
        names = self.project_names()
        keyidx = {"model": 1, "project": 2}.get(group)
        series: dict = {}
        for f in facts:
            k = f[keyidx] if keyidx else "all"
            b = bstart(loc(f[0], tz).replace(tzinfo=None), bucket)
            series.setdefault(k, {}).setdefault(b, Agg()).add(f)
        cur, end = bstart(loc(t0, tz).replace(tzinfo=None), bucket), loc(t1 - 1, tz).replace(tzinfo=None)
        slots = []
        while cur <= end and len(slots) < 20000:
            slots.append(cur); cur = bnext(cur, bucket)
        out = []
        for k, d in series.items():
            pts = []
            zero = Agg()
            for sl in slots:
                p = (d.get(sl) or zero).point(); p["t"] = to_ms(sl, tz); pts.append(p)
            tot = sum((d[x].metric(metric)) for x in d)
            label = self.pname(names, k) if group == "project" else (self.pricing.display_name(k) if group == "model" else "All")
            out.append((tot, {"key": k, "label": label, "points": pts}))
        out.sort(key=lambda x: -x[0])
        return {"bucket": bucket, "group": group, "metric": metric, "timezone": str(tz),
                "range": {"from": t0, "to": t1}, "series": [s for _, s in out], **{"meta": SRC_T}}

    # ---- models
    def models(self, t0, t1, projects_filter, tz, models_filter=None) -> list:
        facts = self.facts(t0, t1, models_filter, projects_filter)
        g = self.group(facts, 1)
        grand = sum(a.total for a in g.values()) or 1
        out = []
        for m, a in g.items():
            mf = [f for f in facts if f[1] == m]
            ns = len(a.sessions)
            out.append({"model": m, "family": family_of(m), "display_name": self.pricing.display_name(m),
                        "input": a.input, "output": a.output, "cache_read": a.cache_read, "cache_write_5m": a.cw5,
                        "cache_write_1h": a.cw1, "cache_write_other": a.cwo, "thinking": a.thinking, "total": a.total,
                        "requests": a.requests, "sessions": ns,
                        "avg_tokens_per_request": round(a.total / a.requests, 1) if a.requests else 0,
                        "avg_tokens_per_session": round(a.total / ns, 1) if ns else 0,
                        "cost_usd": round(a.cost, 6) if a.unpriced < a.requests else None,
                        "priced": self.pricing.entry(m) is not None, "unpriced_requests": a.unpriced,
                        "share_pct": round(100.0 * a.total / grand, 2), "last_used": a.last,
                        "trend": trend(mf, tz, t0, t1)})
        out.sort(key=lambda x: -x["total"])
        return out

    # ---- projects
    def projects(self, t0, t1, sort, tz, models=None) -> list:
        facts = self.facts(t0, t1, models)
        names = self.project_names()
        out = []
        for pid, a in self.group(facts, 2).items():
            pf = [f for f in facts if f[2] == pid]
            mg = {m: x.total for m, x in self.group(pf, 1).items()}
            out.append({"id": pid, "name": self.pname(names, pid), "display_path": (names.get(pid) or {}).get("display_path", pid),
                        "total": a.total, "input": a.input, "output": a.output, "cache_read": a.cache_read,
                        "cache_write": a.cache_write, "cost_usd": round(a.cost, 6), "sessions": len(a.sessions),
                        "requests": a.requests, "models": mg, "last_activity": a.last, "trend": trend(pf, tz, t0, t1)})
        key = {"total": "total", "cost": "cost_usd", "last_activity": "last_activity"}.get(sort or "total")
        if key is None: raise BadRequest("sort must be total|cost|last_activity")
        out.sort(key=lambda x: -(x[key] or 0))
        return out

    def project_detail(self, pid, t0, t1, tz) -> dict:
        names = self.project_names()
        if pid not in names and not self.c.execute("SELECT 1 FROM usage_events WHERE project_id=? LIMIT 1", (pid,)).fetchone():
            raise NotFound(pid)
        base = next((p for p in self.projects(t0, t1, "total", tz) if p["id"] == pid), None) or {
            "id": pid, "name": self.pname(names, pid), "display_path": (names.get(pid) or {}).get("display_path", pid),
            "total": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost_usd": 0, "sessions": 0,
            "requests": 0, "models": {}, "last_activity": None, "trend": []}
        d = self.timeseries(t0, t1, "day", "none", "tokens", None, pid, tz)
        w = self.timeseries(t0, t1, "week", "none", "tokens", None, pid, tz)
        sessions = self.sessions(t0, t1, pid, None, None, "last_ts", "desc", 1, 100)["items"]
        return {**base, "daily": d["series"][0]["points"] if d["series"] else [],
                "weekly": w["series"][0]["points"] if w["series"] else [], "sessions_list": sessions,
                "range": {"from": t0, "to": t1}}

    # ---- sessions
    def _live_ids(self):
        return self.live.active_ids() if self.live else set()

    def sessions(self, t0, t1, project, model, q, sort, order, page, page_size) -> dict:
        w, a = ["s.requests>0", "s.last_ts>=?", "s.first_ts<?"], [t0, t1]
        if project: w.append("s.project_id=?"); a.append(project)
        if model:
            ms = [m for m in model.split(",") if m]
            w.append(f"EXISTS(SELECT 1 FROM usage_events e WHERE e.session_id=s.session_id AND e.model IN ({','.join('?' * len(ms))}))")
            a += ms
        if q:
            like = f"%{q}%"
            w.append("(s.session_id LIKE ? OR s.title LIKE ? OR p.name LIKE ? OR p.display_path LIKE ?)"); a += [like] * 4
        col = {"last_ts": "s.last_ts", "first_ts": "s.first_ts", "total": "(s.input+s.output+s.cache_read+s.cache_write)",
               "cost": "s.cost_usd", "requests": "s.requests", "duration": "(s.last_ts-s.first_ts)"}.get(sort or "last_ts")
        if col is None: raise BadRequest("invalid sort")
        od = "ASC" if (order or "desc").lower() == "asc" else "DESC"
        page, page_size = max(1, page), max(1, min(500, page_size))
        where = " AND ".join(w)
        total = self.c.execute(f"SELECT COUNT(*) FROM sessions s LEFT JOIN projects p ON p.id=s.project_id WHERE {where}", a).fetchone()[0]
        rows = self.c.execute(f"SELECT s.*, p.name pname FROM sessions s LEFT JOIN projects p ON p.id=s.project_id WHERE {where} "
                              f"ORDER BY {col} {od}, s.session_id LIMIT ? OFFSET ?", a + [page_size, (page - 1) * page_size]).fetchall()
        live = self._live_ids()
        return {"total": total, "page": page, "page_size": page_size, "items": [self._sess_item(r, live) for r in rows]}

    def _sess_item(self, r, live):
        try: models = list(json.loads(r["models_json"] or "{}"))
        except ValueError: models = []
        return {"session_id": r["session_id"], "project_id": r["project_id"],
                "project_name": r["pname"] if "pname" in r.keys() and r["pname"] else self._decode(r["project_id"] or ""),
                "title": r["title"], "first_ts": r["first_ts"], "last_ts": r["last_ts"],
                "duration_ms": (r["last_ts"] - r["first_ts"]) if r["last_ts"] is not None and r["first_ts"] is not None else 0,
                "requests": r["requests"], "models": models, "input": r["input"], "output": r["output"],
                "cache_read": r["cache_read"], "cache_write": r["cache_write"], "thinking": r["thinking"],
                "total": r["input"] + r["output"] + r["cache_read"] + r["cache_write"],
                "cost_usd": round(r["cost_usd"] or 0, 6), "unpriced_requests": r["unpriced_requests"],
                "subagent_requests": r["subagent_requests"], "live": r["session_id"] in live}

    def session_detail(self, sid, tz) -> dict:
        r = self.c.execute("SELECT s.*, p.name pname FROM sessions s LEFT JOIN projects p ON p.id=s.project_id WHERE s.session_id=?", (sid,)).fetchone()
        if r is None: raise NotFound(sid)
        item = self._sess_item(r, self._live_ids())
        evs = self.c.execute("SELECT * FROM usage_events WHERE session_id=? ORDER BY ts_ms, id", (sid,)).fetchall()
        facts = [(e["ts_ms"], e["model"], e["project_id"] or "", sid, e["input"], e["output"], e["cache_read"], e["cache_write_5m"],
                  e["cache_write_1h"], e["cache_write_other"], e["thinking"], e["cost_usd"], 1, 1 if e["cost_usd"] is None else 0) for e in evs]
        per_model = []
        for m, a in self.group(facts, 1).items():
            per_model.append({"model": m, "display_name": self.pricing.display_name(m), **a.totals()})
        per_model.sort(key=lambda x: -x["total"])
        cap = 5000
        timeline = [{"ts": e["ts_ms"], "model": e["model"], "agent_id": e["agent_id"], "is_sidechain": bool(e["is_sidechain"]),
                     "input": e["input"], "output": e["output"], "cache_read": e["cache_read"],
                     "cache_write": e["cache_write_5m"] + e["cache_write_1h"] + e["cache_write_other"],
                     "thinking": e["thinking"], "cost_usd": e["cost_usd"]} for e in evs[-cap:]]
        subs = {}
        for e in evs:
            if e["agent_id"] or e["is_sidechain"]:
                d = subs.setdefault(e["agent_id"] or "(sidechain)", {"agent_id": e["agent_id"], "requests": 0, "total": 0,
                                                                    "cost_usd": 0.0, "models": set(), "first_ts": e["ts_ms"], "last_ts": 0})
                d["requests"] += 1
                d["total"] += e["input"] + e["output"] + e["cache_read"] + e["cache_write_5m"] + e["cache_write_1h"] + e["cache_write_other"]
                d["cost_usd"] += e["cost_usd"] or 0; d["models"].add(e["model"]); d["last_ts"] = max(d["last_ts"], e["ts_ms"])
        subagents = [{**d, "models": sorted(d["models"]), "cost_usd": round(d["cost_usd"], 6)} for d in subs.values()]
        files = [{"path": display_path(f["path"]), "offset": f["offset"], "size": f["size"], "missing": bool(f["missing"]),
                  "error": f["error"], "malformed_lines": f["malformed_lines"], "last_ingested_at": f["last_ingested_at"]}
                 for f in self.c.execute("SELECT * FROM ingest_files WHERE id IN (SELECT DISTINCT source_file_id FROM usage_events WHERE session_id=?)", (sid,))]
        rec = [x for x in self.reconciliation()["items"] if x["session_id"] == sid]
        cs = self.c.execute("SELECT * FROM cost_state WHERE session_id=?", (sid,)).fetchone()
        return {**item, "per_model": per_model, "timeline": timeline, "timeline_truncated": len(evs) > cap,
                "subagents": subagents, "files": files,
                "cost_state": ({"total_cost_usd": cs["total_cost_usd"], "observed_ms": cs["observed_ms"],
                                "model_usage": json.loads(cs["model_usage_json"] or "{}"), "source": "cost_state", "accuracy": "actual"}
                               if cs else None),
                "reconciliation": rec, "meta": SRC_T}

    # ---- events
    def events(self, t0, t1, session, model, project, page, page_size) -> dict:
        w, a = ["e.ts_ms>=?", "e.ts_ms<?"], [t0, t1]
        if session: w.append("e.session_id=?"); a.append(session)
        if model: ms = model.split(","); w.append(f"e.model IN ({','.join('?' * len(ms))})"); a += ms
        if project: w.append("e.project_id=?"); a.append(project)
        where = " AND ".join(w)
        page, page_size = max(1, page), max(1, min(1000, page_size))
        total = self.c.execute(f"SELECT COUNT(*) FROM usage_events e WHERE {where}", a).fetchone()[0]
        rows = self.c.execute(f"SELECT e.*, p.name pname FROM usage_events e LEFT JOIN projects p ON p.id=e.project_id WHERE {where} "
                              "ORDER BY e.ts_ms DESC, e.id DESC LIMIT ? OFFSET ?", a + [page_size, (page - 1) * page_size]).fetchall()
        return {"total": total, "page": page, "page_size": page_size, "items": [self._ev(r) for r in rows]}

    def _ev(self, r) -> dict:
        return {"id": r["id"], "ts": r["ts_ms"], "session_id": r["session_id"], "agent_id": r["agent_id"],
                "is_sidechain": bool(r["is_sidechain"]), "project_id": r["project_id"],
                "project_name": (r["pname"] if "pname" in r.keys() else None) or self._decode(r["project_id"] or ""),
                "model": r["model"], "input": r["input"], "output": r["output"], "cache_read": r["cache_read"],
                "cache_write_5m": r["cache_write_5m"], "cache_write_1h": r["cache_write_1h"],
                "cache_write_other": r["cache_write_other"],
                "cache_write": r["cache_write_5m"] + r["cache_write_1h"] + r["cache_write_other"], "thinking": r["thinking"],
                "web_search": r["web_search"], "speed": r["speed"], "inference_geo": r["inference_geo"],
                "cost_usd": r["cost_usd"], "git_branch": r["git_branch"]}

    # ---- live
    def live_view(self) -> dict:
        act = []
        for s in (self.live.sessions if self.live else []):
            m = None
            if s["session_id"]:
                r = self.c.execute("SELECT model FROM usage_events WHERE session_id=? ORDER BY ts_ms DESC LIMIT 1", (s["session_id"],)).fetchone()
                m = r[0] if r else None
            act.append({"pid": s["pid"], "session_id": s["session_id"], "project_name": s["project_name"], "status": s["status"],
                        "updated_at": s["updated_at"], "model_last": m, "kind": s.get("kind")})
        rows = self.c.execute("SELECT e.*, p.name pname FROM usage_events e LEFT JOIN projects p ON p.id=e.project_id "
                              "ORDER BY e.ts_ms DESC, e.id DESC LIMIT 50").fetchall()
        return {"active_sessions": act, "recent_events": [self._ev(r) for r in rows]}

    # ---- limits
    def limits(self) -> dict:
        return limits_mod.get_limits(self.c, self.s)

    # ---- analytics
    def analytics(self, t0, t1, tz, models=None) -> dict:
        facts = self.facts(t0, t1, models)
        tot = self.agg(facts)
        hours = [0] * 24; heat = {}; days = {}
        for f in facts:
            d = loc(f[0], tz)
            t = f[4] + f[5] + f[6] + f[7] + f[8] + f[9]
            hours[d.hour] += t
            heat[(d.weekday(), d.hour)] = heat.get((d.weekday(), d.hour), 0) + t
            k = d.strftime("%Y-%m-%d"); days[k] = days.get(k, 0) + t
        ndays = max(1, (loc(t1 - 1, tz).date() - loc(t0, tz).date()).days + 1)
        span = t1 - t0
        prev = self.agg(self.facts(t0 - span, t0, models))
        growth = round(100.0 * (tot.total - prev.total) / prev.total, 2) if prev.total else None
        gm = self.group(facts, 1); gp = self.group(facts, 2); names = self.project_names()
        mm = max(gm.items(), key=lambda kv: kv[1].total) if gm else None
        pp = max(gp.items(), key=lambda kv: kv[1].total) if gp else None
        # projection for the current month
        now = int(time.time() * 1000)
        nl = loc(now, tz).replace(tzinfo=None)
        m0 = to_ms(nl.replace(day=1, hour=0, minute=0, second=0, microsecond=0), tz)
        so_far = self.agg(self.facts(m0, now + 1, models))
        dim = calendar.monthrange(nl.year, nl.month)[1]
        w0 = max(m0, now - 7 * DAY)
        recent = self.agg(self.facts(w0, now + 1, models))
        recent_days = max(1.0, (now - w0) / DAY)
        remaining = max(0.0, dim - (nl.day - 1 + (nl.hour * 3600 + nl.minute * 60) / 86400.0))
        proj = {"tokens": int(so_far.total + recent.total / recent_days * remaining),
                "cost_usd": round(so_far.cost + recent.cost / recent_days * remaining, 4),
                "method": "month-to-date + average daily usage of the last 7 days (or since month start) x remaining days",
                "accuracy": "estimate"}
        return {"peak_hours": [{"hour_of_day": h, "total": hours[h]} for h in range(24)],
                "peak_days": [{"date": k, "total": v} for k, v in sorted(days.items(), key=lambda kv: -kv[1])[:5]],
                "avg_daily": round(tot.total / ndays, 1), "avg_per_session": round(tot.total / len(tot.sessions), 1) if tot.sessions else 0,
                "most_used_model": ({"model": mm[0], "display_name": self.pricing.display_name(mm[0]), "total": mm[1].total} if mm else None),
                "top_project": ({"id": pp[0], "name": self.pname(names, pp[0]), "total": pp[1].total} if pp else None),
                "growth_pct": growth, "projected_month": proj,
                "heatmap": [{"dow": d, "hour": h, "total": heat.get((d, h), 0)} for d in range(7) for h in range(24)],
                "days_in_range": ndays, "timezone": str(tz), "meta": SRC_T}

    # ---- drilldown
    def drilldown(self, level, key, tz) -> dict:
        names = self.project_names()
        def day_bounds(day):
            d = datetime.strptime(day, "%Y-%m-%d"); return to_ms(d, tz), to_ms(d + timedelta(days=1), tz)
        def children(facts, fn, label=lambda k: k):
            g = {}
            for f in facts: g.setdefault(fn(f), Agg()).add(f)
            return [{"key": k, "label": label(k), **a.totals(), "last_activity": a.last} for k, a in sorted(g.items())]
        try:
            if level == "root":
                facts = self.facts(0, 4_102_444_800_000)
                return {"level": level, "key": "", "child_level": "year", "totals": self.agg(facts).totals(),
                        "children": children(facts, lambda f: str(loc(f[0], tz).year))}
            if level == "year":
                y = int(key); a, b = to_ms(datetime(y, 1, 1), tz), to_ms(datetime(y + 1, 1, 1), tz)
                facts = self.facts(a, b)
                return {"level": level, "key": key, "child_level": "month", "totals": self.agg(facts).totals(),
                        "children": children(facts, lambda f: loc(f[0], tz).strftime("%Y-%m"))}
            if level == "month":
                d = datetime.strptime(key, "%Y-%m"); n = bnext(d, "month")
                facts = self.facts(to_ms(d, tz), to_ms(n, tz))
                return {"level": level, "key": key, "child_level": "day", "totals": self.agg(facts).totals(),
                        "children": children(facts, lambda f: loc(f[0], tz).strftime("%Y-%m-%d"))}
            if level == "day":
                a, b = day_bounds(key); facts = self.facts(a, b)
                kids = children(facts, lambda f: f[3] or "(none)")
                for k in kids:
                    r = self.c.execute("SELECT s.title, p.name FROM sessions s LEFT JOIN projects p ON p.id=s.project_id WHERE s.session_id=?", (k["key"],)).fetchone()
                    k["title"] = r["title"] if r else None; k["project_name"] = r["name"] if r else None
                return {"level": level, "key": key, "child_level": "session", "totals": self.agg(facts).totals(), "children": kids}
            if level == "session":
                evs = self.c.execute("SELECT e.*, p.name pname FROM usage_events e LEFT JOIN projects p ON p.id=e.project_id "
                                     "WHERE e.session_id=? ORDER BY e.ts_ms LIMIT 5000", (key,)).fetchall()
                facts = self.facts(0, 4_102_444_800_000, session=key)
                return {"level": level, "key": key, "child_level": "event", "totals": self.agg(facts).totals(),
                        "children": [self._ev(e) for e in evs]}
        except (ValueError, TypeError) as e:
            if isinstance(e, BadRequest): raise
            raise BadRequest(f"invalid key for level {level}")
        raise BadRequest("level must be root|year|month|day|session")

    # ---- cost
    def cost(self, t0, t1, tz) -> dict:
        facts = self.facts(t0, t1)
        names = self.project_names()
        tot = self.agg(facts)
        def rows(idx, namer):
            return sorted(({"key": k, "label": namer(k), "cost_usd": round(a.cost, 6), "requests": a.requests, "total": a.total,
                            "unpriced_requests": a.unpriced} for k, a in self.group(facts, idx).items()), key=lambda x: -x["cost_usd"])
        daily = {}
        for f in facts:
            k = loc(f[0], tz).strftime("%Y-%m-%d"); daily[k] = daily.get(k, 0.0) + (f[11] or 0.0)
        # cache savings: price cache reads/writes as plain input tokens of the same model (priced events only)
        actual = without = 0.0
        for m, a in self.group([f for f in facts if f[13] == 0], 1).items():
            ip = self.pricing.input_price(m)
            if ip is None: continue
            actual += a.cost
            without += a.cost - self._cache_cost(m, a) + (a.cache_read + a.cache_write) * ip / 1e6
        cmp_ = []
        for m, a in self.group(facts, 1).items():
            cmp_.append({"model": m, "display_name": self.pricing.display_name(m), "cost_usd": round(a.cost, 6), "output_tokens": a.output,
                         "cost_per_1k_output": round(a.cost / (a.output / 1000.0), 6) if a.output and a.unpriced < a.requests else None})
        nsess = len(tot.sessions)
        return {"range": {"from": t0, "to": t1}, "total_cost_usd": round(tot.cost, 6), "unpriced_requests": tot.unpriced,
                "by_model": rows(1, self.pricing.display_name), "by_project": rows(2, lambda k: self.pname(names, k)),
                "by_session": rows(3, lambda k: k)[:50], "daily": [{"date": k, "cost_usd": round(v, 6)} for k, v in sorted(daily.items())],
                "cache_savings": {"actual_cost": round(actual, 6), "cost_without_cache": round(without, 6), "savings": round(without - actual, 6),
                                  "note": "Cache reads/writes re-priced as ordinary input tokens at the model's standard input price."},
                "cost_per_request": round(tot.cost / tot.requests, 6) if tot.requests else 0,
                "cost_per_session": round(tot.cost / nsess, 6) if nsess else 0, "model_comparison": sorted(cmp_, key=lambda x: -x["cost_usd"]),
                "meta": SRC_C}

    def _cache_cost(self, m, a: Agg) -> float:
        """Cost attributable to cache tokens at standard rates (used for the savings estimate)."""
        e = self.pricing.entry(m)
        return (a.cache_read * e["cache_read"] + (a.cw5 + a.cwo) * e["cache_write_5m"] + a.cw1 * e["cache_write_1h"]) / 1e6

    # ---- reconciliation
    def reconciliation(self) -> dict:
        tr = {}
        for r in self.c.execute("SELECT session_id,model,SUM(input) i,SUM(output) o,SUM(cache_read) cr,"
                                "SUM(cache_write_5m+cache_write_1h+cache_write_other) cw,SUM(thinking) th,"
                                "SUM(COALESCE(cost_usd,0)) cost, COUNT(*) n FROM usage_events GROUP BY session_id,model"):
            tr[(r["session_id"], r["model"])] = {"input": r["i"], "output": r["o"], "cache_read": r["cr"], "cache_write": r["cw"],
                                                 "thinking": r["th"], "cost_usd": r["cost"], "requests": r["n"]}
        items = []; sums = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost_usd": 0.0}
        for cs in self.c.execute("SELECT * FROM cost_state"):
            try: mu = json.loads(cs["model_usage_json"] or "{}")
            except ValueError: mu = {}
            for m in sorted(set(mu) | {k[1] for k in tr if k[0] == cs["session_id"]}):
                d = mu.get(m, {})
                c = {"input": int(d.get("inputTokens", 0)), "output": int(d.get("outputTokens", 0)),
                     "cache_read": int(d.get("cacheReadInputTokens", 0)), "cache_write": int(d.get("cacheCreationInputTokens", 0)),
                     "thinking": int(d.get("thinkingTokens", 0)), "cost_usd": float(d.get("costUSD", 0.0))}
                t = tr.get((cs["session_id"], m), {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "thinking": 0, "cost_usd": 0.0, "requests": 0})
                un = {k: max(0, c[k] - t[k]) for k in ("input", "output", "cache_read", "cache_write", "thinking")}
                un["cost_usd"] = round(max(0.0, c["cost_usd"] - t["cost_usd"]), 6)
                for k in sums: sums[k] += un[k]
                items.append({"session_id": cs["session_id"], "model": m, "cost_state": c, "transcript": {**t, "cost_usd": round(t["cost_usd"], 6)},
                              "unattributed": un, "tokens_match": all(un[k] == 0 and t[k] <= c[k] for k in ("input", "output", "cache_read", "cache_write")),
                              "cost_diff_usd": round(t["cost_usd"] - c["cost_usd"], 6),
                              "transcript_exceeds_cost_state": any(t[k] > c[k] for k in ("input", "output", "cache_read", "cache_write")),
                              "snapshot_observed_ms": cs["observed_ms"]})
        items.sort(key=lambda x: (x["session_id"], x["model"]))
        return {"items": items, "unattributed_totals": {**sums, "cost_usd": round(sums["cost_usd"], 6)},
                "note": "cost-state is Claude Code's own snapshot (may be stale) and includes background requests that are never written to transcripts.",
                "meta": {"source": "cost_state", "accuracy": "actual"}}

    # ---- search
    def search(self, q, tz) -> dict:
        q = (q or "").strip()
        if not q: return {"sessions": [], "projects": [], "models": [], "dates": []}
        like = f"%{q}%"
        sess = [{"session_id": r["session_id"], "title": r["title"], "project_name": r["pname"], "last_ts": r["last_ts"]} for r in self.c.execute(
            "SELECT s.session_id,s.title,s.last_ts,p.name pname FROM sessions s LEFT JOIN projects p ON p.id=s.project_id "
            "WHERE s.session_id LIKE ? OR s.title LIKE ? OR p.name LIKE ? ORDER BY s.last_ts DESC LIMIT 10", (like, like, like))]
        projs = [{"id": r["id"], "name": r["name"], "display_path": display_path(r["display_path"])} for r in self.c.execute(
            "SELECT * FROM projects WHERE id LIKE ? OR name LIKE ? OR display_path LIKE ? ORDER BY last_seen DESC LIMIT 10", (like, like, like))]
        models = [{"model": r["model_id"], "display_name": self.pricing.display_name(r["model_id"]), "family": r["family"]}
                  for r in self.c.execute("SELECT * FROM models WHERE model_id LIKE ? OR display_name LIKE ? LIMIT 10", (like, like))]
        dates = []
        if re.fullmatch(r"\d{4}(-\d{1,2}){0,2}", q):
            g = {}
            for f in self.facts(0, 4_102_444_800_000):
                k = loc(f[0], tz).strftime("%Y-%m-%d")
                if k.startswith(q) or k.replace("-0", "-").startswith(q): g.setdefault(k, Agg()).add(f)
            dates = [{"date": k, "total": a.total, "requests": a.requests} for k, a in sorted(g.items(), reverse=True)[:10]]
        return {"sessions": sess, "projects": projs, "models": models, "dates": dates}

    # ---- alerts
    def alerts(self, status=None) -> list:
        now = int(time.time() * 1000)
        self.c.execute("UPDATE alerts SET status='active', snoozed_until=NULL WHERE status='snoozed' AND snoozed_until<=?", (now,))
        rows = self.c.execute("SELECT * FROM alerts" + (" WHERE status=?" if status else "") + " ORDER BY created_at DESC LIMIT 500",
                              (status,) if status else ()).fetchall()
        return [{"id": r["id"], "rule": r["rule"], "severity": r["severity"], "title": r["title"],
                 "detail": json.loads(r["detail_json"] or "{}"), "created_at": r["created_at"], "status": r["status"],
                 "snoozed_until": r["snoozed_until"]} for r in rows]

    def alert_rules(self) -> list:
        return [{"rule": r["rule"], "enabled": bool(r["enabled"]), "params": json.loads(r["params_json"] or "{}")}
                for r in self.c.execute("SELECT * FROM alert_rules ORDER BY rule")]

    # ---- pricing
    def pricing_view(self) -> dict:
        return {"current": self.pricing.data, "versions": [{"version": r["version"], "source": r["source"], "fetched_at": r["fetched_at"]}
                                                           for r in self.c.execute("SELECT version,source,fetched_at FROM pricing_versions ORDER BY fetched_at")]}

    # ---- export
    def export(self, kind, fmt, t0, t1, tz):
        if kind == "events":
            hdr = ["timestamp", "session_id", "agent_id", "project", "model", "input", "output", "cache_read", "cache_write_5m",
                   "cache_write_1h", "cache_write_other", "thinking", "web_search", "speed", "inference_geo", "cost_usd"]
            rows = [[iso(r["ts_ms"], tz), r["session_id"], r["agent_id"], r["project_id"], r["model"], r["input"], r["output"],
                     r["cache_read"], r["cache_write_5m"], r["cache_write_1h"], r["cache_write_other"], r["thinking"],
                     r["web_search"], r["speed"], r["inference_geo"], r["cost_usd"]]
                    for r in self.c.execute("SELECT * FROM usage_events WHERE ts_ms>=? AND ts_ms<? ORDER BY ts_ms", (t0, t1))]
        elif kind == "sessions":
            hdr = ["session_id", "project", "first", "last", "requests", "subagent_requests", "input", "output", "cache_read",
                   "cache_write", "thinking", "cost_usd", "models"]
            rows = [[r["session_id"], r["project_id"], iso(r["first_ts"], tz), iso(r["last_ts"], tz), r["requests"], r["subagent_requests"],
                     r["input"], r["output"], r["cache_read"], r["cache_write"], r["thinking"], round(r["cost_usd"] or 0, 6),
                     " ".join(json.loads(r["models_json"] or "{}"))]
                    for r in self.c.execute("SELECT * FROM sessions WHERE requests>0 AND last_ts>=? AND first_ts<? ORDER BY first_ts", (t0, t1))]
        elif kind == "daily":
            hdr = ["date", "input", "output", "cache_read", "cache_write", "thinking", "total", "requests", "cost_usd"]
            g = {}
            for f in self.facts(t0, t1): g.setdefault(loc(f[0], tz).strftime("%Y-%m-%d"), Agg()).add(f)
            rows = [[k, a.input, a.output, a.cache_read, a.cache_write, a.thinking, a.total, a.requests, round(a.cost, 6)] for k, a in sorted(g.items())]
        else:
            raise BadRequest("kind must be events|sessions|daily")
        if fmt == "json":
            return f"ccc-{kind}.json", "application/json", json.dumps([dict(zip(hdr, r)) for r in rows]).encode()
        if fmt != "csv": raise BadRequest("format must be csv|json")
        buf = io.StringIO(); w = csv.writer(buf); w.writerow(hdr)
        for r in rows:  # neutralise spreadsheet formula injection in text cells
            w.writerow([("'" + x) if isinstance(x, str) and x[:1] in "=+-@" else x for x in r])
        return f"ccc-{kind}.csv", "text/csv", buf.getvalue().encode()
