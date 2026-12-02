"""FastAPI app: routes, SSE, security middleware, static frontend."""
from __future__ import annotations
import anyio, asyncio, contextlib, json, logging, os, posixpath, re, secrets, sqlite3, threading, time
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from starlette.requests import ClientDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse

from . import __version__, files as files_mod, limits as limits_mod
from .admin_api import AdminApi
from .alerts import AlertEngine, seed_rules
from .config import (RESTART_KEYS, Settings, display_path, load_settings, save_settings, validate_settings)
from .db import connect, open_db
from .events import Bus
from .ingest import Ingestor
from .live import LiveSessions
from .pairing import Pairing, PairError, deep_link, qr_svg
from .pricing import Pricing, family_of
from .queries import BadRequest, NotFound, Queries, parse_when, resolve_range
from .watcher import Watcher
from .sysmon import SystemMonitor
from .netmon import NetMonitor
from .platform import get_platform

log = logging.getLogger("ccc.api")
PLACEHOLDER = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Laptop Monitor</title>
<meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="font-family:system-ui;margin:2rem">
<h1>Laptop Monitor</h1><p>The frontend has not been built yet (<code>frontend/dist</code> is missing).
The API is running: see <a href="/api/health">/api/health</a>.</p></body></html>"""
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"


def ensure_token(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        t = path.read_text().strip()
        if t: return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f: f.write(t)
    os.chmod(path, 0o600)
    return t


LOCAL_ONLY = ("/api/devices", "/api/pair/start", "/api/pair/qr", "/api/settings")  # never served to remote hosts
# Headers a reverse proxy adds. `tailscale serve` always sets X-Forwarded-For/-Host (and Tailscale-User-* for user-owned
# nodes) but passes the client's Host header through unchanged, so a tailnet peer can send `Host: 127.0.0.1:<port>`.
# Any request carrying one of these came through a proxy and is never treated as local, whatever its Host says.
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip",
                 "tailscale-user-login", "tailscale-user-name", "tailscale-user-profile-pic", "tailscale-funnel-request",
                 "tailscale-app-capabilities")
PAIR_BODY_MAX = 4096
SSE_RECHECK_S = 10.0   # how often an open event stream re-checks that its device is still linked


def norm_path(path: str) -> str:
    """Canonical form of a request path for allow/deny checks (collapsed slashes, dot segments, no trailing slash, lower case)."""
    p = posixpath.normpath(re.sub(r"/+", "/", "/" + (path or ""))).lower()   # single leading slash: normpath keeps "//"
    return p.rstrip("/") or "/"


def is_local_only(path: str) -> bool:
    n = norm_path(path)
    return any(n == p or n.startswith(p + "/") for p in LOCAL_ONLY)


class Security:
    """Pure ASGI middleware: Host allow-list (DNS rebinding), token + Origin for local mutating requests, and the
    remote (Tailscale) rules.

    remote_hosts: names that a local reverse proxy (`tailscale serve`) forwards as the Host header. The server still binds
    127.0.0.1 only. A request with a remote Host must (1) carry the tailnet identity header that tailscale serve adds,
    (2) not have come through Funnel (the public internet), and (3) carry `Authorization: Bearer <device token>` of a linked
    phone (only POST /api/pair, which creates one, is exempt). Remote writes are limited to POST /api/pair and
    POST /api/files/upload (and only for a device whose upload permission is on). Device and pairing management is local only.
    """
    REMOTE_METHODS = ("GET", "HEAD")
    UPLOAD_PATH = "/api/files/upload"
    PAIR_PATH = "/api/pair"

    def __init__(self, app, port: int, token: str, remote_hosts=(), authenticate=lambda tok: None):
        self.app, self.token = app, token
        self.authenticate = authenticate  # callable(bearer token) -> device dict | None (also records last_seen)
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{h}" for h in self.hosts}
        self.remote_hosts = remote_hosts   # list shared with Settings, so changes apply without a restart where possible
        self.remote = {h.lower() for h in remote_hosts}

    async def _deny(self, send, code, msg, headers=()):
        body = json.dumps({"error": msg}).encode()
        await send({"type": "http.response.start", "status": code, "headers": [(b"content-type", b"application/json"),
                                                                            (b"content-length", str(len(body)).encode()), *headers]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":     # no websocket routes exist; refuse rather than bypass the rules below
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope["headers"]}
        host = h.get("host", "").lower()
        proxied = any(k in h for k in PROXY_HEADERS)
        if proxied and host not in self.remote:
            return await self._deny(send, 403, "invalid Host header for a proxied request")
        if host in self.remote:
            method, path = scope["method"], scope["path"]
            if "tailscale-funnel-request" in h:
                return await self._deny(send, 403, "public (Funnel) access is not allowed")
            if not h.get("tailscale-user-login"):
                return await self._deny(send, 403, "remote access requires a Tailscale tailnet identity")
            if is_local_only(path):
                return await self._deny(send, 403, "this is only available on the laptop itself")
            is_pair = method == "POST" and path == self.PAIR_PATH
            is_upload = method == "POST" and path == self.UPLOAD_PATH
            if method not in self.REMOTE_METHODS and not (is_pair or is_upload):
                return await self._deny(send, 403, "remote access is read-only")
            if method not in self.REMOTE_METHODS and "origin" in h:
                return await self._deny(send, 403, "remote writes must not carry an Origin header")
            if not is_pair:
                auth = h.get("authorization", "")
                tok = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
                # sqlite lookup (+ occasional last_seen write) off the event loop: a busy database must not stall every request
                dev = await anyio.to_thread.run_sync(self.authenticate, tok) if tok else None
                if dev is None:
                    return await self._deny(send, 401, "a valid device token is required (link this phone from the dashboard)",
                                            [(b"www-authenticate", b"Bearer")])
                if is_upload and not dev["can_upload"]:
                    return await self._deny(send, 403, "uploads are not enabled for this device")
                scope["ccc_device"] = dev
            scope["ccc_remote"] = True
            return await self.app(scope, receive, send)
        if host not in self.hosts:
            return await self._deny(send, 403, "invalid Host header")
        if scope["method"] in ("POST", "PUT", "DELETE", "PATCH"):
            if not secrets.compare_digest(h.get("x-ccc-token", ""), self.token):
                return await self._deny(send, 403, "missing or invalid X-CCC-Token")
            if "origin" in h and h["origin"] not in self.origins:
                return await self._deny(send, 403, "invalid Origin")
        return await self.app(scope, receive, send)


class Services:
    def __init__(self, settings: Settings, admin_transport=None):
        self.s = settings
        self.bus = Bus()
        self.pricing = Pricing.load(settings.pricing_path)
        self.conn = open_db(settings.db_path)  # migrations
        self.ing = Ingestor(settings, self.pricing, on_inserted=self._on_inserted)
        self.live = LiveSessions(settings, self.bus)
        self.alerts = AlertEngine(settings, open_db(settings.db_path), self.bus)
        self.watcher = Watcher(settings, self.ing, self.bus, self.alerts, on_cycle=lambda: None)
        self.pairing = Pairing(lambda: connect(settings.db_path))
        self.admin = AdminApi(lambda: connect(settings.db_path), transport=admin_transport)
        self.sysmon = SystemMonitor(settings, lambda: connect(settings.db_path), self.bus, self.alerts,
                                    live_pids=lambda: {x["pid"]: x["session_id"] for x in self.live.sessions})
        self.sysmon.ingest_state = self.ingest_state
        self.netmon = NetMonitor(lambda: connect(settings.db_path), self.sysmon, settings=settings, alerts=self.alerts)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.claude_on = settings.claude_module

    def _on_inserted(self, res):
        self.bus.publish("usage", {"count": res.inserted, "last_ts": res.last_ts, "models": sorted(res.models)})

    def ingest_state(self):
        """(stalled, reason): watcher down, or a transcript has complete unread lines for > N minutes."""
        if not self.s.claude_module: return False, ""
        if not self.watcher.running: return True, "file watcher is not running"
        if not self.ing.backfill_state.get("done"): return False, ""
        en, p = self.alerts._rule("ingest_stalled")
        lag_ms = int(p.get("minutes", 5)) * 60_000
        now = time.time()
        c = self.qconn()
        try:
            rows = c.execute('SELECT path, size, "offset" FROM ingest_files WHERE missing=0 AND last_ingested_at>?',
                             (int(now * 1000) - 2 * 86_400_000,)).fetchall()
        finally: c.close()
        for r in rows:
            try:
                st = os.stat(r["path"])
            except OSError:
                continue
            if st.st_size > r["offset"] and now - st.st_mtime > lag_ms / 1000:
                try:
                    with open(r["path"], "rb") as f:
                        f.seek(r["offset"]); chunk = f.read(min(st.st_size - r["offset"], 65536))
                except OSError:
                    continue
                if b"\n" in chunk:
                    return True, f"{os.path.basename(r['path'])} has unread complete lines for > {lag_ms // 60000} min"
        return False, ""

    def qconn(self) -> sqlite3.Connection:
        return connect(self.s.db_path)

    def start(self):
        def backfill():
            try:
                self.ing.backfill()
                limits_mod.ingest_statusline(self.conn, self.s.statusline_dir)
                self.alerts.evaluate()
            except Exception:
                log.exception("backfill failed")
                self.ing.backfill_state["done"] = True
            self.bus.publish("health", {"backfill": self.ing.backfill_state})
        def live_loop():
            while not self._stop.wait(self.s.live_poll):
                try: self.live.poll()
                except Exception: log.exception("live poll failed")
        def admin_loop():
            while not self._stop.is_set():
                self.admin.refresh()
                if self._stop.wait(900): break
        self.claude_on = self.s.claude_module     # optional module: only if Claude Code's projects dir exists
        if not self.claude_on: self.ing.backfill_state["done"] = True
        if self.claude_on:
            self.live.poll()
            self.watcher.start()
        try: self.sysmon.start()
        except Exception: log.exception("system monitor failed to start")
        try: self.netmon.start()
        except Exception: log.exception("network monitor failed to start")
        for fn, name in ((backfill, "ccc-backfill"), (live_loop, "ccc-live"), (admin_loop, "ccc-admin")):
            if fn is admin_loop and not self.admin.configured: continue
            if not self.claude_on and fn is not admin_loop: continue
            t = threading.Thread(target=fn, name=name, daemon=True); t.start(); self._threads.append(t)

    def stop(self):
        self._stop.set()
        self.sysmon.stop()
        self.netmon.stop()
        if self.claude_on: self.watcher.stop()
        for t in self._threads: t.join(timeout=5)
        self.ing.close()


def platform_name() -> str:
    return get_platform().name


def create_app(settings: Settings | None = None, start_services: bool = True, admin_transport=None) -> FastAPI:
    settings = settings or load_settings()
    svc = Services(settings, admin_transport=admin_transport)
    token = ensure_token(settings.token_path)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if start_services: svc.start()
        try: yield
        finally:
            if start_services: svc.stop()

    app = FastAPI(title="Laptop Monitor", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc = svc
    app.add_middleware(Security, port=settings.port, token=token, remote_hosts=settings.remote_hosts,
                       authenticate=svc.pairing.authenticate)

    @app.exception_handler(BadRequest)
    async def _bad(_, e): return JSONResponse({"error": str(e)}, 400)
    @app.exception_handler(NotFound)
    async def _nf(_, e): return JSONResponse({"error": f"not found: {e.args[0] if e.args else ''}"}, 404)

    @contextlib.contextmanager
    def Q():
        conn = svc.qconn()
        try: yield Queries(conn, settings, svc.pricing, svc.live), conn
        finally: conn.close()

    def common(request: Request, default_days=7, need_range=True):
        p = request.query_params
        try: tz = ZoneInfo(p.get("tz")) if p.get("tz") else settings.tz
        except Exception: raise BadRequest("invalid tz")
        models = [m for m in (p.get("models") or "").split(",") if m] or None
        prov = p.get("provider") or "all"
        if prov not in ("all", "claude", "fable", "combined"): raise BadRequest("provider must be all|claude|fable")
        if prov in ("claude", "fable"):
            conn = svc.qconn()
            try: known = [r[0] for r in conn.execute("SELECT DISTINCT model FROM usage_hourly")]
            finally: conn.close()
            pm = [m for m in known if (family_of(m) == "fable") == (prov == "fable")]
            models = [m for m in (models or pm) if m in pm] or ["__no_model__"]
        t0, t1 = resolve_range(p.get("from"), p.get("to"), tz, days=default_days)
        return t0, t1, models, p.get("project") or None, tz

    def ipage(request, key, default):
        try: return int(request.query_params.get(key, default))
        except ValueError: raise BadRequest(f"{key} must be an integer")

    # ---------------------------------------------------------------- routes
    def _file_err(e: files_mod.FileError):
        return JSONResponse({"error": e.msg}, e.status)

    @app.get("/api/files")
    def files_list(path: str = ""):
        try: return files_mod.list_dir(settings, path)
        except files_mod.FileError as e: return _file_err(e)

    @app.get("/api/files/download")
    def files_download(path: str = ""):
        try: real = files_mod.download_target(settings, path)
        except files_mod.FileError as e: return _file_err(e)
        from urllib.parse import quote
        name = os.path.basename(real)
        ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;%' else "_" for c in name) or "download"
        cd = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
        return FileResponse(real, media_type="application/octet-stream", headers={"Content-Disposition": cd})

    @app.post("/api/files/upload")
    async def files_upload(request: Request, name: str = ""):
        up = files_mod.Upload(settings, name)
        try:
            await anyio.to_thread.run_sync(up.open)
            cl = request.headers.get("content-length")
            try: declared = int(cl) if cl is not None else None
            except ValueError: declared = None
            await anyio.to_thread.run_sync(up.check_declared, declared)
            buf, BUF = bytearray(), 1 << 20  # batch small ASGI chunks: one worker-thread hop + statvfs per MiB
            async for chunk in request.stream():
                buf += chunk
                if len(buf) >= BUF:
                    await anyio.to_thread.run_sync(up.write, bytes(buf)); buf.clear()
            if buf: await anyio.to_thread.run_sync(up.write, bytes(buf))
            saved, size = await anyio.to_thread.run_sync(up.commit)
        except files_mod.FileError as e:
            up.abort(); return _file_err(e)
        except ClientDisconnect:
            up.abort(); return Response(status_code=499)  # nobody is listening; just clean up quietly
        except BaseException:
            up.abort(); raise
        files_mod.notify_received(saved)
        return {"saved_as": saved, "size": size}

    @app.get("/api/health")
    def health():
        with Q() as (q, _):
            h = q.health([svc.admin.source()], dict(svc.ing.backfill_state),
                          {"running": svc.watcher.running, "mode": svc.watcher.mode})
        st = svc.sysmon.status()
        h["system"] = st
        h["sources"].append({"id": "system", "name": "Laptop metrics (/proc, /sys, psutil)",
                             "status": "stale" if st["stale"] else "ok", "detail": f"1 s sampling, processes every {st['proc_interval_s']:g} s",
                             "last_seen": st["last_sample_at"]})
        h["server_time"] = int(time.time() * 1000)
        return h

    @app.get("/api/overview")
    def overview(request: Request):
        t0, t1, models, project, tz = common(request)
        with Q() as (q, _): return q.overview(t0, t1, models, project, tz)

    @app.get("/api/timeseries")
    def timeseries(request: Request):
        t0, t1, models, project, tz = common(request)
        p = request.query_params
        with Q() as (q, _):
            return q.timeseries(t0, t1, p.get("bucket", "day"), p.get("group", "none"), p.get("metric", "tokens"), models, project, tz)

    @app.get("/api/models")
    def models_(request: Request):
        t0, t1, m, project, tz = common(request)
        with Q() as (q, _): return q.models(t0, t1, project, tz, m)

    @app.get("/api/projects")
    def projects(request: Request):
        t0, t1, m, _p, tz = common(request)
        with Q() as (q, _): return q.projects(t0, t1, request.query_params.get("sort"), tz, m)

    @app.get("/api/projects/{pid}")
    def project(pid: str, request: Request):
        t0, t1, _m, _p, tz = common(request, default_days=30)
        with Q() as (q, _): return q.project_detail(pid, t0, t1, tz)

    @app.get("/api/sessions")
    def sessions(request: Request):
        t0, t1, models, project, tz = common(request)
        p = request.query_params
        with Q() as (q, _):
            return q.sessions(t0, t1, project, p.get("model") or ",".join(models or []) or None, p.get("q"), p.get("sort"),
                              p.get("order"), ipage(request, "page", 1), ipage(request, "page_size", 50))

    @app.get("/api/sessions/{sid}")
    def session(sid: str, request: Request):
        tz = common(request)[4]
        with Q() as (q, _): return q.session_detail(sid, tz)

    @app.get("/api/events")
    def events(request: Request):
        t0, t1, models, project, tz = common(request, default_days=30)
        p = request.query_params
        with Q() as (q, _):
            return q.events(t0, t1, p.get("session"), ",".join(models or []) or None, project, ipage(request, "page", 1), ipage(request, "page_size", 100))

    @app.get("/api/live")
    def live():
        svc.live.poll()
        with Q() as (q, _): return q.live_view()

    @app.get("/api/limits")
    def limits():
        with Q() as (q, _): return q.limits()

    @app.get("/api/analytics")
    def analytics(request: Request):
        t0, t1, m, _p, tz = common(request, default_days=30)
        with Q() as (q, _): return q.analytics(t0, t1, tz, m)

    @app.get("/api/drilldown")
    def drilldown(request: Request):
        p = request.query_params
        try: tz = ZoneInfo(p.get("tz")) if p.get("tz") else settings.tz
        except Exception: raise BadRequest("invalid tz")
        with Q() as (q, _): return q.drilldown(p.get("level", "root"), p.get("key", ""), tz)

    @app.get("/api/cost")
    def cost(request: Request):
        t0, t1, _m, _p, tz = common(request, default_days=30)
        with Q() as (q, _): return q.cost(t0, t1, tz)

    @app.get("/api/reconciliation")
    def reconciliation():
        with Q() as (q, _): return q.reconciliation()

    @app.get("/api/search")
    def search(request: Request):
        tz = common(request)[4]
        with Q() as (q, _): return q.search(request.query_params.get("q", ""), tz)

    @app.get("/api/alerts")
    def alerts_list(status: str | None = None):
        with Q() as (q, _): return q.alerts(status)

    def _alert_action(aid: int, sql: str, args: tuple):
        with Q() as (q, conn):
            cur = conn.execute(sql, args + (aid,))
            if cur.rowcount == 0: raise NotFound(aid)
            svc.bus.publish("alert", {"id": aid})
            return {"ok": True, "id": aid}

    @app.post("/api/alerts/{aid}/dismiss")
    def dismiss(aid: int):
        return _alert_action(aid, "UPDATE alerts SET status='dismissed' WHERE id=?", ())

    @app.post("/api/alerts/{aid}/snooze")
    async def snooze(aid: int, request: Request):
        try: body = await request.json(); mins = int(body["minutes"])
        except Exception: raise BadRequest("body must be {\"minutes\": <int>}")
        if not 1 <= mins <= 43200: raise BadRequest("minutes must be between 1 and 43200")
        until = int(time.time() * 1000) + mins * 60_000
        return _alert_action(aid, "UPDATE alerts SET status='snoozed', snoozed_until=? WHERE id=?", (until,))

    def _settings_view(conn=None):
        with Q() as (q, _):
            return {"settings": settings.public(), "alert_rules": q.alert_rules(),
                    "effective": {"timezone": settings.tz_name, "claude_dir": display_path(str(settings.claude_dir))},
                    "restart_required_keys": sorted(RESTART_KEYS)}

    @app.get("/api/settings")
    def get_settings(): return _settings_view()

    @app.put("/api/settings")
    async def put_settings(request: Request):
        try: body = await request.json()
        except Exception: raise BadRequest("invalid JSON body")
        if not isinstance(body, dict): raise BadRequest("body must be an object")
        new = body.get("settings", {k: v for k, v in body.items() if k != "alert_rules"})
        rules = body.get("alert_rules", [])
        clean, errs = validate_settings(new if isinstance(new, dict) else {})
        if not isinstance(new, dict): errs.append("settings must be an object")
        if errs: return JSONResponse({"error": "; ".join(errs)}, 400)
        if not isinstance(rules, list) or not all(isinstance(r, dict) and isinstance(r.get("rule"), str) for r in rules):
            raise BadRequest("alert_rules must be a list of {rule, enabled, params}")
        with Q() as (q, conn):
            known = {r["rule"] for r in q.alert_rules()}
            for r in rules:
                if r["rule"] not in known: raise BadRequest(f"unknown rule {r['rule']}")
                if "params" in r and not isinstance(r["params"], dict): raise BadRequest("params must be an object")
            for r in rules:
                if "enabled" in r: conn.execute("UPDATE alert_rules SET enabled=? WHERE rule=?", (1 if r["enabled"] else 0, r["rule"]))
                if "params" in r: conn.execute("UPDATE alert_rules SET params_json=? WHERE rule=?", (json.dumps(r["params"]), r["rule"]))
        if clean:
            settings.apply(clean)
            try: save_settings(settings, clean)
            except OSError as e: return JSONResponse({"error": f"could not save settings: {e.strerror}"}, 500)
        v = _settings_view(); v["restart_required"] = sorted(set(clean) & RESTART_KEYS)
        return v

    @app.get("/api/pricing")
    def pricing():
        with Q() as (q, _): return q.pricing_view()

    @app.get("/api/admin-usage")
    def admin_usage():
        with Q() as (q, conn):
            r = conn.execute("SELECT value FROM kv WHERE key='admin_api_data'").fetchone()
            return {**svc.admin.source(), "data": json.loads(r[0]) if r else None,
                    "note": "Billed API-organisation usage only; never combined with Claude Code subscription usage."}


    # ---------------------------------------------------------------- optional modules
    @app.get("/api/modules")
    def modules():
        return {"claude": settings.claude_module, "platform": platform_name(), "capabilities": get_platform().capabilities()}

    # ---------------------------------------------------------------- phone pairing and linked devices
    def _laptop_name() -> str:
        import socket
        return (settings.laptop_name or socket.gethostname() or "Laptop").strip()[:60]

    def _remote_url() -> str | None:
        if settings.remote_url: return settings.remote_url
        return f"http://{settings.remote_hosts[0]}" if settings.remote_hosts else None

    @app.post("/api/pair/start")
    def pair_start():
        """Local only (needs the dashboard token): one-time code + deep link for the phone."""
        c = svc.pairing.start()
        url, name = _remote_url(), _laptop_name()
        return {**c, "url": url, "name": name, "link": deep_link(url, c["code"], name),
                "remote_ready": url is not None,
                "warning": None if url else "Remote access is off. Run `remote on` (needs the Tailscale app) so the phone can reach this laptop."}

    @app.get("/api/pair/qr")
    def pair_qr(c: str = ""):
        from .pairing import normalize_code
        code = normalize_code(c)
        if not code or len(code) != 8: raise BadRequest("c must be the 8-character pairing code")
        text = deep_link(_remote_url(), code, _laptop_name())
        return Response(qr_svg(text), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @app.post("/api/pair")
    async def pair(request: Request):
        """Remote allowed, no bearer: exchange a one-time code for a device token. The body is capped (unauthenticated)."""
        try: declared = int(request.headers.get("content-length") or 0)
        except ValueError: declared = 0
        if declared > PAIR_BODY_MAX: return JSONResponse({"error": "request body too large"}, 413)
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > PAIR_BODY_MAX: return JSONResponse({"error": "request body too large"}, 413)
        try: body = json.loads(bytes(raw))
        except Exception: raise BadRequest("body must be {\"code\": ..., \"name\": ...}")
        if not isinstance(body, dict) or not isinstance(body.get("code"), str): raise BadRequest("body must be {\"code\": ..., \"name\": ...}")
        try: token, dev = svc.pairing.redeem(body["code"], body.get("name"))
        except PairError as e:
            return JSONResponse({"error": e.msg}, e.status, headers={"Retry-After": str(e.retry_after)} if e.retry_after else None)
        return {"token": token, "device": dev, "laptop_name": _laptop_name()}

    @app.get("/api/devices")
    def devices_list():
        return {"devices": svc.pairing.list(), "pairing_locked_s": svc.pairing.locked_for()}

    @app.delete("/api/devices/{dev_id}")
    def device_revoke(dev_id: int):
        if not svc.pairing.revoke(dev_id): raise NotFound(dev_id)
        return {"ok": True}

    @app.patch("/api/devices/{dev_id}")
    async def device_patch(dev_id: int, request: Request):
        try: body = await request.json()
        except Exception: raise BadRequest("body must be {\"can_upload\": true|false}")
        if not isinstance(body, dict) or not isinstance(body.get("can_upload"), bool): raise BadRequest("body must be {\"can_upload\": true|false}")
        if not svc.pairing.set_upload(dev_id, body["can_upload"]): raise NotFound(dev_id)
        return {"ok": True}

    # ---------------------------------------------------------------- laptop monitoring
    def _ms(v, default):
        if v in (None, ""): return default
        try: return int(v)
        except ValueError:
            try: return parse_when(v, settings.tz)
            except Exception: raise BadRequest(f"invalid time {v!r}")

    @app.get("/api/system")
    def system():
        return svc.sysmon.snapshot()

    @app.get("/api/system/series")
    def system_series(seconds: int = 300):
        if not 1 <= seconds <= 900: raise BadRequest("seconds must be 1..900")
        return {"interval_s": svc.sysmon.interval, "points": svc.sysmon.ring_series(seconds)}

    SYS_METRICS = {"cpu", "load1", "cpu_temp", "freq", "user", "system", "iowait", "mem_pct", "mem_used", "swap_pct", "net_rx", "net_tx",
                   "disk_read", "disk_write", "gpu_util", "gpu_mem_pct", "gpu_temp", "gpu_power", "battery_pct", "psi_mem",
                   "cpu_core_max", "pch_temp", "acpi_temp", "nvme_temp", "wifi_temp", "throttle_pct", "cpu_power"}

    @app.get("/api/system/history")
    def system_history(request: Request):
        p = request.query_params
        now = int(time.time() * 1000)
        t1 = _ms(p.get("to"), now); t0 = _ms(p.get("from"), t1 - 3_600_000)
        if t0 >= t1: raise BadRequest("from must be before to")
        metrics = [m for m in (p.get("metrics") or "cpu,mem_pct,swap_pct").split(",") if m]
        bad = [m for m in metrics if m not in SYS_METRICS]
        if bad: raise BadRequest(f"unknown metrics: {', '.join(bad)}")
        return svc.sysmon.history(t0, t1, metrics)

    @app.get("/api/system/processes")
    def processes(request: Request):
        p = request.query_params
        sort = p.get("sort", "cpu")
        if sort not in ("cpu", "rss", "mem", "gpu", "io", "pid", "name"): raise BadRequest("sort must be cpu|rss|gpu|io|pid|name")
        try: limit = max(1, min(1000, int(p.get("limit", 200))))
        except ValueError: raise BadRequest("limit must be an integer")
        q = (p.get("q") or "").lower().strip()
        cat = p.get("category")
        with svc.sysmon.lock: procs = list(svc.sysmon.procs); ts = svc.sysmon.procs_ts
        if q: procs = [x for x in procs if q in x["name"].lower() or q in (x["command"] or "").lower() or q == str(x["pid"]) or q in (x["user"] or "")]
        if cat: procs = [x for x in procs if x["category"] == cat]
        if sort in ("pid", "name"): procs = sorted(procs, key=lambda x: x[sort] if sort == "pid" else x["name"].lower())
        else: procs = svc.sysmon.top(sort, len(procs), procs)
        cats: dict[str, dict] = {}
        with svc.sysmon.lock: allp = list(svc.sysmon.procs)
        for x in allp:
            if not x["category"]: continue
            c = cats.setdefault(x["category"], {"category": x["category"], "label": x["category_label"], "count": 0, "cpu": 0.0, "rss": 0})
            c["count"] += 1; c["cpu"] += x["cpu"] or 0; c["rss"] += x["rss"] or 0
        return {"ts": ts, "total": len(allp), "matched": len(procs), "processes": procs[:limit],
                "categories": sorted(cats.values(), key=lambda c: -c["cpu"]),
                "notes": {"cpu": "CPU % is per core (100% = one full core), like top. cpu_norm divides by thread count.",
                          "io": "Per-process disk I/O is only readable for your own processes (others need root).",
                          "gpu": "Per-process GPU memory needs a working NVIDIA driver.",
                          "command": "Command lines are redacted (tokens, passwords, keys, URL credentials, long opaque strings)."}}

    @app.get("/api/system/processes/{pid}")
    def process_detail(pid: int, request: Request):
        d = svc.sysmon.process_detail(pid)
        if d is None: raise NotFound(pid)
        if request.scope.get("ccc_remote"):   # argv redaction is heuristic: phones get only the short summary, no cwd
            d["command_full"] = None; d["cwd"] = None
        return d

    @app.get("/api/system/process-history")
    def process_history(request: Request):
        p = request.query_params
        try: hours = max(1, min(24 * 30, int(p.get("hours", 24))))
        except ValueError: raise BadRequest("hours must be an integer")
        now = int(time.time() * 1000)
        t0 = _ms(p.get("from"), None); t1 = _ms(p.get("to"), None)
        if t0 is not None and t1 is not None and t0 >= t1: raise BadRequest("from must be before to")
        return svc.sysmon.process_history(p.get("name") or None, hours, t0=t0, t1=t1)

    @app.get("/api/system/storage-history")
    def storage_history(days: int = 30):
        if not 1 <= days <= 3650: raise BadRequest("days must be 1..3650")
        return {"days": days, "samples": svc.sysmon.storage_history(days)}

    @app.get("/api/system/export")
    def system_export(request: Request):
        p = request.query_params
        now = int(time.time() * 1000)
        t1 = _ms(p.get("to"), now); t0 = _ms(p.get("from"), t1 - 7 * 86_400_000)
        fmt = p.get("format", "csv")
        if fmt not in ("csv", "json"): raise BadRequest("format must be csv|json")
        if t1 - t0 > 400 * 86_400_000: raise BadRequest("export range is limited to 400 days")
        rows = svc.sysmon.export_rows(t0, t1)
        if fmt == "json":
            return Response(json.dumps(rows), media_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="laptop-metrics.json"'})
        import csv, io
        cols = sorted({k for r in rows for k in r}, key=lambda k: (k not in ("minute_utc_ms", "samples"), k))
        buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=cols); w.writeheader(); w.writerows(rows)
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="laptop-metrics.csv"'})

    # ---------------------------------------------------------------- phone view (compact; polled every few seconds)
    _ai_cache = {"t": 0.0, "v": None}

    def _ai_summary():
        now = time.time()
        if _ai_cache["v"] is not None and now - _ai_cache["t"] < 15: return _ai_cache["v"]
        svc.live.poll()
        tz = settings.tz
        t0, t1 = resolve_range(None, None, tz, days=1)
        with Q() as (q, _):
            ov = q.overview(t0, t1, None, None, tz)
            lv = q.live_view()
            al = [a for a in q.alerts("active")][:5]
        lim = ov.get("limits_summary") or {}
        v = {"today": ov.get("today"), "top_model": ov.get("top_model"),
             "limits": {k: {f: (lim.get(k) or {}).get(f) for f in ("status", "used_pct", "resets_at_ms", "accuracy", "note")}
                        for k in ("five_hour", "seven_day")},
             "sessions": [{"project": x["project_name"], "status": x["status"], "model": x["model_last"], "updated_at": x["updated_at"]}
                          for x in lv["active_sessions"]],
             "alerts": [{"severity": a["severity"], "rule": a["rule"], "title": a["title"], "created_at": a["created_at"]} for a in al]}
        _ai_cache.update(t=now, v=v)
        return v

    @app.get("/api/mobile")
    def mobile():
        snap = svc.sysmon.snapshot()
        L = snap.get("latest") or {}
        cpu, mem, bat, net = L.get("cpu") or {}, L.get("mem") or {}, L.get("battery") or {}, L.get("net") or {}
        th = (L.get("thermal") or {})
        mounts = [{"mount": m["mountpoint"], "free": m["free"], "total": m["total"], "percent": m["percent"], "removable": m["removable"]}
                  for m in (snap.get("storage") or {}).get("mounts", []) if not m.get("loop") and m.get("total")]
        series = svc.sysmon.ring_series(300)[::5]
        with svc.sysmon.lock: procs = list(svc.sysmon.procs)
        pick = lambda key: [{"name": x["name"], "cpu": x["cpu"], "rss": x["rss"], "category": x["category_label"]}
                            for x in svc.sysmon.top(key, 5, procs)]
        ai = None
        if settings.claude_module:
            try: ai = _ai_summary()
            except Exception:
                log.exception("mobile AI summary failed")
        try: lan = svc.netmon.brief()
        except Exception:
            log.exception("mobile network summary failed"); lan = None
        return {"server_time": int(time.time() * 1000), "stale": (snap.get("health") or {}).get("stale", True), "ts": L.get("ts"),
                "host": (snap.get("info") or {}).get("model"), "uptime_s": L.get("uptime_s"),
                "cpu": {"total": cpu.get("total"), "load": cpu.get("load"), "freq_mhz": cpu.get("freq_mhz"),
                        "temp_c": th.get("cpu_package_c", cpu.get("temp_c")), "throttling": (cpu.get("throttle") or th.get("throttle") or {}).get("throttling")},
                "mem": {f: mem.get(f) for f in ("total", "used", "available", "percent", "swap_total", "swap_used", "swap_percent")},
                "battery": {f: bat.get(f) for f in ("present", "percent", "status", "ac_online", "health_pct", "seconds_remaining")},
                "net": {"rx_bps": net.get("rx_bps"), "tx_bps": net.get("tx_bps")},
                "disk_io": {f: (L.get("disk_io") or {}).get(f) for f in ("read_bps", "write_bps")},
                "storage": mounts,
                "series": [{"t": p["t"], "cpu": p.get("cpu"), "mem": p.get("mem_pct"), "temp": p.get("cpu_temp")} for p in series],
                "top_cpu": pick("cpu"), "top_mem": pick("rss"), "ai": ai, "lan": lan}

    @app.get("/api/network")
    def network(request: Request):
        """Wi-Fi link, connection quality, laptop data usage, per-app TCP usage and devices on the LAN (phone app)."""
        try: days = int(request.query_params.get("days", "1"))
        except ValueError: days = 1
        return svc.netmon.snapshot(days=days)

    @app.get("/api/providers")
    def providers(request: Request):
        """Claude vs Fable split. Both come from the same Claude Code transcripts; Fable = model family 'fable'."""
        t0, t1, _m, project, tz = common(request)
        with Q() as (q, _):
            facts = q.facts(t0, t1, None, project)
            out = {}
            for prov in ("claude", "fable"):
                fs = [f for f in facts if (family_of(f[1]) == "fable") == (prov == "fable")]
                a = q.agg(fs)
                models = sorted({f[1] for f in fs})
                out[prov] = {"totals": a.totals(), "models": models}
        return {"range": {"from": t0, "to": t1}, "providers": out,
                "note": "Fable models (claude-fable-*) are served through Claude Code on this machine; their usage is read from the same "
                        "transcripts. Subscription limits are shared across all models, so there is no separate Fable credit balance to show."}

    @app.get("/api/export")
    def export(request: Request):
        t0, t1, _m, _p, tz = common(request, default_days=36500)
        p = request.query_params
        with Q() as (q, _):
            name, mime, data = q.export(p.get("kind", "events"), p.get("format", "csv"), t0, t1, tz)
        return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/stream")
    async def stream(request: Request):
        sub = svc.bus.subscribe(asyncio.get_running_loop())
        dev = request.scope.get("ccc_device")
        async def gen():
            try:
                yield ": connected\n\n"
                idle = 0.0
                checked = time.monotonic()
                while True:
                    if dev is not None and time.monotonic() - checked >= SSE_RECHECK_S:   # a revoked phone stops streaming
                        checked = time.monotonic()
                        if not await anyio.to_thread.run_sync(svc.pairing.exists, dev["id"]): break
                    try:
                        ev, data = await asyncio.wait_for(sub.q.get(), 1.0)
                        idle = 0.0
                        yield f"event: {ev}\ndata: {json.dumps(data)}\n\n"
                    except asyncio.TimeoutError:
                        idle += 1.0
                        if idle >= 15:
                            idle = 0.0; yield ": heartbeat\n\n"
                        if await request.is_disconnected(): break
            finally:
                svc.bus.unsubscribe(sub)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------------- static / SPA
    def index_html(remote: bool = False) -> str:
        p = settings.frontend_dist / "index.html"
        try: html = p.read_text(encoding="utf-8")
        except OSError: html = PLACEHOLDER
        if remote: return html  # read-only: remote viewers never receive the write token
        meta = f'<meta name="ccc-token" content="{token}">'
        return html.replace("</head>", meta + "</head>", 1) if "</head>" in html else meta + html

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def api_404(rest: str):
        raise HTTPException(404, "unknown API endpoint")

    @app.get("/{path:path}")
    def static(path: str, request: Request):
        dist = settings.frontend_dist
        headers = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
        if path:
            try:
                root = dist.resolve(); target = (dist / path).resolve()
                target.relative_to(root)
                if target.is_file() and target.name != "index.html":
                    return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})
            except (ValueError, OSError):
                raise HTTPException(404, "not found")
            if "." in path.rsplit("/", 1)[-1]:
                raise HTTPException(404, "not found")
        return HTMLResponse(index_html(bool(request.scope.get("ccc_remote"))), headers=headers)

    return app


def app_factory() -> FastAPI:
    return create_app()
