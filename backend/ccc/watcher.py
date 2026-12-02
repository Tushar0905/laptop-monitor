"""watchdog (inotify) watcher with per-file debounce plus a periodic stat-only safety sweep."""
from __future__ import annotations
import logging, os, threading, time

from .db import open_db
from . import limits as limits_mod

log = logging.getLogger("ccc.watcher")
try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except Exception:  # pragma: no cover
    Observer = None
    FileSystemEventHandler = object


class _Handler(FileSystemEventHandler):
    def __init__(self, w): self.w = w
    def on_any_event(self, event):
        if getattr(event, "is_directory", False): return
        for p in (getattr(event, "src_path", None), getattr(event, "dest_path", None)):
            if p and str(p).endswith(".jsonl"): self.w.schedule(str(p))


class Watcher:
    def __init__(self, settings, ingestor, bus=None, alerts=None, on_cycle=None):
        self.s, self.ing, self.bus, self.alerts = settings, ingestor, bus, alerts
        self.on_cycle = on_cycle
        self.mode = "stopped"
        self.running = False
        self._pending: dict[str, float] = {}
        self._cv = threading.Condition()
        self._obs = None
        self._thread = None
        self._conn = None
        self._stop = False

    def schedule(self, path: str):
        with self._cv:
            self._pending[path] = time.monotonic() + self.s.debounce_ms / 1000.0
            self._cv.notify()

    def _start_observer(self):
        if Observer is None or self._obs is not None or not self.s.projects_dir.is_dir(): return
        try:
            o = Observer(); o.schedule(_Handler(self), str(self.s.projects_dir), recursive=True); o.daemon = True; o.start()
            self._obs = o; self.mode = "inotify"
        except Exception as e:
            log.warning("inotify unavailable (%s); using polling sweep", e.__class__.__name__)
            self._obs = None; self.mode = "poll"

    def start(self):
        self._conn = open_db(self.s.db_path)
        self._stop = False
        self.running = True
        self.mode = "poll"
        self._start_observer()
        self._thread = threading.Thread(target=self._run, name="ccc-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop = True
        with self._cv: self._cv.notify_all()
        if self._obs is not None:
            try: self._obs.stop(); self._obs.join(timeout=3)
            except Exception: pass
            self._obs = None
        if self._thread: self._thread.join(timeout=5)
        self.running = False; self.mode = "stopped"
        if self._conn:
            try: self._conn.close()
            except Exception: pass

    def sweep(self):
        try:
            self.ing.scan()
            if limits_mod.ingest_statusline(self._conn, self.s.statusline_dir):
                if self.bus: self.bus.publish("limits", {})
            if self.alerts: self.alerts.evaluate()
            if self.on_cycle: self.on_cycle()
        except Exception:
            log.exception("sweep failed")

    def _run(self):
        interval = self.s.sweep_interval if self.mode == "inotify" else min(self.s.sweep_interval, 5.0)
        next_sweep = time.monotonic() + interval
        while not self._stop:
            with self._cv:
                now = time.monotonic()
                due = [p for p, t in self._pending.items() if t <= now]
                for p in due: self._pending.pop(p, None)
                if not due:
                    nxt = min([next_sweep] + list(self._pending.values()))
                    self._cv.wait(timeout=max(0.02, min(1.0, nxt - now)))
            if self._stop: break
            for p in due:
                try:
                    r = self.ing.ingest_file(p)
                    if r.inserted and self.alerts: self.alerts.evaluate()
                except Exception:
                    log.exception("watcher ingest failed")
            if time.monotonic() >= next_sweep:
                self._start_observer()
                interval = self.s.sweep_interval if self.mode == "inotify" else min(self.s.sweep_interval, 5.0)
                self.sweep()
                next_sweep = time.monotonic() + interval
