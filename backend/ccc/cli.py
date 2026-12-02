"""Laptop Monitor command line: python3 -m ccc.cli <command> (the `ccc` wrapper script calls this)."""
from __future__ import annotations
import json, logging, os, subprocess, sys, time, urllib.request

from . import limits as limits_mod
from .config import load_settings, display_path
from .db import backup as db_backup, open_db
from .ingest import Ingestor, rebuild_rollups, reprice as do_reprice, verify as do_verify
from .pricing import Pricing


def _fmt(n): return f"{n:,}"


def cmd_ingest(s, args):
    pr = Pricing.load(s.pricing_path)
    ing = Ingestor(s, pr)
    t = time.time()
    r = ing.scan(force="--force" in args)
    n_snap = limits_mod.ingest_statusline(ing.conn, s.statusline_dir)
    dt = time.time() - t
    c = ing.conn
    one = lambda q: c.execute(q).fetchone()[0]
    print(f"claude dir        : {display_path(str(s.claude_dir))} ({'found' if s.projects_dir.is_dir() else 'NOT FOUND'})")
    print(f"files known       : {one('SELECT COUNT(*) FROM ingest_files WHERE kind=\"transcript\"')} "
          f"(missing {one('SELECT COUNT(*) FROM ingest_files WHERE missing=1')}, with errors {one('SELECT COUNT(*) FROM ingest_files WHERE error IS NOT NULL')})")
    print(f"this run          : +{_fmt(r.inserted)} events, {_fmt(r.duplicates)} duplicates skipped, {_fmt(r.malformed)} malformed lines, {n_snap} limit snapshots, {dt:.1f}s")
    print(f"unique events     : {_fmt(one('SELECT COUNT(*) FROM usage_events'))}")
    print(f"duplicates skipped (cumulative): {_fmt(one('SELECT COALESCE(SUM(duplicates),0) FROM ingest_files'))}; "
          f"malformed (cumulative): {_fmt(one('SELECT COALESCE(SUM(malformed_lines),0) FROM ingest_files'))}")
    print("per model:")
    for m in c.execute("SELECT model, COUNT(*) n, SUM(input+output+cache_read+cache_write_5m+cache_write_1h+cache_write_other) t, "
                       "SUM(COALESCE(cost_usd,0)) cost, SUM(cost_usd IS NULL) unp FROM usage_events GROUP BY model ORDER BY t DESC"):
        print(f"  {m['model']:<24} requests={_fmt(m['n']):>8} tokens={_fmt(m['t']):>16} cost=${m['cost']:.2f}" + (f" (unpriced {m['unp']})" if m['unp'] else ""))
    print(f"total est. cost   : ${one('SELECT COALESCE(SUM(cost_usd),0) FROM usage_events'):.2f}")
    errs = c.execute("SELECT path,error FROM ingest_files WHERE error IS NOT NULL").fetchall()
    for e in errs: print(f"  ERROR {e['path'].rsplit('/', 1)[-1]}: {e['error']}")
    return 1 if errs else 0


def cmd_verify(s, args):
    c = open_db(s.db_path)
    probs = do_verify(c)
    ev = c.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
    hr = c.execute("SELECT COUNT(*) FROM usage_hourly").fetchone()[0]
    if probs:
        print(f"VERIFY FAILED: {len(probs)} mismatches"); [print("  " + p) for p in probs[:30]]; return 1
    print(f"verify OK: {ev} events == {hr} hourly rollup rows and all session aggregates")
    return 0


def cmd_reprice(s, args):
    n = do_reprice(open_db(s.db_path), Pricing.load(s.pricing_path))
    print(f"repriced {n} events; rollups rebuilt"); return 0


def cmd_backup(s, args):
    p = db_backup(open_db(s.db_path), s.backups_dir, s.backup_keep); print(p); return 0


def cmd_export(s, args):
    from .queries import Queries, resolve_range
    kind = args[0] if args else "events"; fmt = args[1] if len(args) > 1 else "csv"
    out = args[2] if len(args) > 2 else str(s.data_dir / f"export-{kind}.{fmt}")
    c = open_db(s.db_path)
    t0, t1 = resolve_range(None, None, s.tz, days=36500)
    name, _, data = Queries(c, s, Pricing.load(s.pricing_path)).export(kind, fmt, t0, t1, s.tz)
    if out == "-": sys.stdout.buffer.write(data)
    else:
        with open(out, "wb") as f: f.write(data)
        print(out)
    return 0


def cmd_serve(s, args):
    import uvicorn
    from .api import create_app
    if s.host not in ("127.0.0.1", "localhost", "::1") and "--i-know-this-exposes-data" not in args:
        print(f"refusing to bind {s.host}: this dashboard exposes private laptop data. Use --i-know-this-exposes-data to override.", file=sys.stderr)
        return 2
    from logging.handlers import RotatingFileHandler
    s.logs_dir.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(s.logs_dir / "ccc.log", maxBytes=5 * 1024 * 1024, backupCount=3)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh.setFormatter(fmt)
    root = logging.getLogger(); root.setLevel(logging.INFO); root.addHandler(fh)
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level="warning", access_log=False, timeout_graceful_shutdown=3)
    return 0


def cmd_port(s, args): print(s.port); return 0


def cmd_health(s, args):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{s.port}/api/health", timeout=3) as r:
            h = json.load(r)
    except Exception:
        return 1
    b = h["backfill"]
    progress = "done" if b["done"] else f"{b['files_done']}/{b['files_total']}"
    print(f"status={h['status']} backfill={progress} "
          f"watcher={h['watcher']['mode']} last_event_at={h['last_event_at']}")
    return 0


def _plat():
    from .platform import get_platform
    return get_platform()


def _healthy(s, wait: float = 0) -> bool:
    end = time.time() + wait
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{s.port}/api/health", timeout=2): return True
        except Exception:
            if time.time() >= end: return False
            time.sleep(0.5)


def _pidfile(s): return s.data_dir / "ccc.pid"


def _fallback_pid(s):
    try: pid = int(_pidfile(s).read_text())
    except (OSError, ValueError): return None
    import psutil   # os.kill(pid, 0) would TERMINATE the process on Windows
    try: cmd = psutil.Process(pid).cmdline()
    except (psutil.Error, OSError): return None
    # a stale pid file may name a pid the OS has since reused: only ever treat our own server as "ours" (stop kills it)
    return pid if ("ccc.cli" in cmd and "serve" in cmd) else None


NOT_INSTALLED_HELP = ("The background service is not installed, so `start` has nothing to start.\n"
                      "  - run `ccc install-service` once (starts at every login, no admin needed), then `ccc start`, or\n"
                      "  - run in this terminal without a service: `ccc serve`.")


def cmd_start(s, args):
    """Start the dashboard. Never installs a service: that only happens through `install-service`."""
    p = _plat()
    st = p.service_status()
    if st.get("supported"):
        if not st["installed"]:
            print(NOT_INSTALLED_HELP, file=sys.stderr); return 1
        r = p.service_control("restart" if st["active"] else "start")
        if not r["ok"]: print(r["detail"], file=sys.stderr); return 1
    else:   # no service manager: detached background process with a pid file
        if _fallback_pid(s) is None:
            s.data_dir.mkdir(parents=True, exist_ok=True)
            kw = {"creationflags": 0x00000208 | 0x08000000} if sys.platform.startswith("win") else {"start_new_session": True}
            proc = subprocess.Popen([sys.executable, "-m", "ccc.cli", "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, cwd=str(s.root / "backend"), **kw)
            _pidfile(s).write_text(str(proc.pid))
    if _healthy(s, 30): print(f"running: http://127.0.0.1:{s.port}/"); return 0
    print("started, but the health check did not answer within 30 s (see `logs`)", file=sys.stderr); return 1


def cmd_stop(s, args):
    p = _plat()
    if p.service_status().get("active"): r = p.service_control("stop"); print("stopped" if r["ok"] else r["detail"]); return 0 if r["ok"] else 1
    pid = _fallback_pid(s)
    if pid:
        import signal; os.kill(pid, signal.SIGTERM); _pidfile(s).unlink(missing_ok=True); print("stopped"); return 0
    print("not running"); return 0


def cmd_restart(s, args):
    cmd_stop(s, args); return cmd_start(s, args)


def cmd_status(s, args):
    st = _plat().service_status()
    pid = _fallback_pid(s)
    print(f"service  : {'active' if st.get('active') else 'inactive'} ({'installed' if st.get('installed') else 'not installed'}; {st.get('detail')})" if st.get("supported")
          else f"process  : {'pid ' + str(pid) if pid else 'not running'} (no service manager here)")
    ok = _healthy(s)
    print(f"url      : http://127.0.0.1:{s.port}/\nhealth   : {'ok' if ok else 'NOT responding'}")
    return 0 if ok else 3


def cmd_logs(s, args):
    f = s.logs_dir / "ccc.log"
    n = next((int(a) for a in args if a.isdigit()), 100)
    try: lines = f.read_text(errors="replace").splitlines()[-n:]
    except OSError: print("no log yet"); return 0
    print("\n".join(lines)); return 0


def cmd_install_service(s, args):
    r = _plat().service_install(s, sys.executable, enable=True)
    print(r["detail"]); return 0 if r["ok"] else 1


def cmd_uninstall_service(s, args):
    r = _plat().service_uninstall(); print(r["detail"]); return 0 if r["ok"] else 1


def cmd_url(s, args): print(f"http://127.0.0.1:{s.port}/"); return 0


def cmd_pair(s, args):
    """Print a one-time pairing code, link and QR (terminal) without opening the dashboard. Needs the server running."""
    tok = (s.data_dir / "token").read_text().strip() if (s.data_dir / "token").exists() else ""
    req = urllib.request.Request(f"http://127.0.0.1:{s.port}/api/pair/start", method="POST", data=b"{}",
                                 headers={"X-CCC-Token": tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r: d = json.load(r)
    except Exception as e:
        print(f"could not reach the dashboard on port {s.port} ({e.__class__.__name__}); start it first", file=sys.stderr); return 1
    print(f"Pairing code : {d['code']}  (valid {d['ttl_s'] // 60} minutes, one use)\nLink         : {d['link']}")
    if d.get("warning"): print("Note         : " + d["warning"])
    try:
        import segno; segno.make(d["link"], error="m").terminal(compact=True)
    except Exception: pass
    return 0


def cmd_remote(s, args):
    from . import remote
    sub = args[0] if args else "status"
    def restart():
        p = _plat()
        if p.service_status().get("active"): return p.service_control("restart")["ok"]
        return False
    try:
        if sub == "on":
            r = remote.remote_on(s, restart)
            print(f"Remote access on: {r['url']}")
            if r["note"]: print(r["note"])
            print("Server restarted." if r["restarted"] else "Restart the dashboard (`ccc restart`) for the change to take effect.")
            print("Next: open the dashboard > Phones > Link a phone, or run `ccc pair`.")
        elif sub == "off":
            r = remote.remote_off(s, restart)
            print("Remote access off." + ("" if r["tailscale_found"] else " (tailscale not found; only the setting was cleared)"))
            if not r["restarted"]: print("Restart the dashboard (`ccc restart`) for the change to take effect.")
        elif sub == "status":
            d = remote.remote_status(s)
            print(f"tailscale : {'found' if d['tailscale_found'] else 'not installed'}  state: {d['state'] or '-'}  name: {d['name'] or '-'}")
            print(f"dashboard : remote_hosts={d['remote_hosts']} url={d['remote_url'] or '-'}")
            if d["serve"]: print(d["serve"])
        else:
            print("usage: remote on|off|status", file=sys.stderr); return 2
    except remote.RemoteError as e:
        print(str(e), file=sys.stderr); return 1
    return 0


def cmd_version(s, args):
    from . import __version__; print(__version__); return 0


COMMANDS = {"ingest": cmd_ingest, "verify": cmd_verify, "reprice": cmd_reprice, "backup": cmd_backup, "export": cmd_export,
            "serve": cmd_serve, "port": cmd_port, "health": cmd_health, "start": cmd_start, "stop": cmd_stop,
            "restart": cmd_restart, "status": cmd_status, "logs": cmd_logs, "install-service": cmd_install_service,
            "uninstall-service": cmd_uninstall_service, "url": cmd_url, "pair": cmd_pair, "remote": cmd_remote, "version": cmd_version}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMMANDS:
        print("usage: ccc {%s}" % "|".join(COMMANDS), file=sys.stderr); return 2
    return COMMANDS[argv[0]](load_settings(), argv[1:]) or 0


if __name__ == "__main__":
    sys.exit(main())
