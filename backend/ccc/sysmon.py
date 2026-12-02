"""Live laptop monitoring. Read-only: psutil plus the OS layer (ccc.platform: Linux /proc and /sys, nvidia-smi only when the NVIDIA driver is bound).

Raw 1 s samples live in a RAM ring buffer (15 min). Once per minute an aggregate row (min/avg/max per metric) is
written to SQLite (`sys_minute`), completed hours are rolled into `sys_hourly`, and both are pruned by retention
settings — so the database never grows by one row per second.

Nothing here kills, renices, mounts, repairs or SMART-tests anything. Storage capacity comes from statvfs (metadata
cached by the kernel), executed in a guarded thread with a timeout so a slow/failing removable drive can never hang
the collector, and removable drives are polled far less often.
"""
from __future__ import annotations
import json, logging, os, platform, re, shutil, socket, subprocess, threading, time
from collections import deque
from pathlib import Path

import psutil

log = logging.getLogger("ccc.sysmon")
MIN = 60_000
HOUR = 3_600_000
RING_SECONDS = 900

# --------------------------------------------------------------------------------------------- redaction
_SENSITIVE = r"(pass(word|wd|phrase)?|secret|token|api[-_]?key|apikey|auth|credential|cookie|session[-_]?key|private[-_]?key|access[-_]?key|bearer|pwd|key|pat|sig(nature)?|jwt)"
_FLAG_EQ = re.compile(rf"^(--?[\w.-]*{_SENSITIVE}[\w.-]*)=(.+)$", re.I)
_FLAG_ALONE = re.compile(rf"^--?[\w.-]*{_SENSITIVE}[\w.-]*$", re.I)
_ENV_KV = re.compile(rf"^([A-Za-z_][\w]*{_SENSITIVE}[\w]*)=(.+)$", re.I)
_URL_CRED = re.compile(r"(\w+://)[^/@\s:]+:[^/@\s]+@")
_QUERY = re.compile(rf"([?&][\w.-]*{_SENSITIVE}[\w.-]*=)[^&\s]+", re.I)
_PREFIXED = re.compile(r"\b(sk-ant-[\w-]+|sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abpr]-[\w-]+|AKIA[0-9A-Z]{16}|eyJ[\w-]{10,}\.[\w-]+\.[\w-]+)")
_OPAQUE = re.compile(r"(?<![\w/.])(?=[A-Za-z0-9_+=/-]*\d)(?=[A-Za-z0-9_+=/-]*[A-Za-z])(?![A-Za-z0-9_+=-]*/[A-Za-z0-9_.-]*/)[A-Za-z0-9_+=/-]{32,}(?![\w/])")
_AUTH_HDR = re.compile(r"\b(Bearer|Basic|Token|Digest)\s+\S+", re.I)
_HDR_KV = re.compile(rf"([\w-]*{_SENSITIVE}[\w-]*\s*:\s*)\S+", re.I)
_JSON_KV = re.compile(rf"(?P<k>['\"][\w-]*{_SENSITIVE}[\w-]*['\"]\s*:\s*)(?P<q>['\"])[^'\"]*(?P=q)", re.I)
_SHORT_P = re.compile(r"^-p(?=.)(.+)$")  # mysql -pSECRET style
R = "[redacted]"


_PW_SHORT_FLAG_PROGS = {"mysql", "mysqldump", "mariadb", "sshpass", "mysqladmin", "psql"}
_USER_PASS_FLAGS = {"-u", "--user", "--proxy-user"}


def redact_args(args: list[str]) -> list[str]:
    """Redact values that look like secrets from a process argv. Conservative: prefers over-redaction."""
    out, skip_next = [], False
    prog = os.path.basename(args[0]) if args else ""
    prev = ""
    for a in args:
        if skip_next:
            out.append(R); skip_next = False; prev = a; continue
        if prog in _PW_SHORT_FLAG_PROGS:
            if a == "-p" and prog == "sshpass": out.append(a); skip_next = True; prev = a; continue
            m = _SHORT_P.match(a)
            if m and prog != "psql": out.append("-p" + R); prev = a; continue
        if prev in _USER_PASS_FLAGS and ":" in a:
            out.append(a.split(":", 1)[0] + ":" + R); prev = a; continue
        prev = a
        m = _FLAG_EQ.match(a)
        if m: out.append(f"{m.group(1)}={R}"); continue
        m = _ENV_KV.match(a)
        if m: out.append(f"{m.group(1)}={R}"); continue
        if _FLAG_ALONE.match(a):
            out.append(a); skip_next = True; continue
        a = _AUTH_HDR.sub(lambda m: m.group(1) + " " + R, a)
        a = _JSON_KV.sub(lambda m: m.group("k") + m.group("q") + R + m.group("q"), a)
        a = _HDR_KV.sub(lambda m: m.group(1) + R, a)
        a = _URL_CRED.sub(lambda m: m.group(1) + R + "@", a)
        a = _QUERY.sub(lambda m: m.group(1) + R, a)
        a = _PREFIXED.sub(R, a)
        a = _OPAQUE.sub(R, a)
        out.append(a)
    return out


def command_summary(cmdline: list[str] | None, limit: int = 160) -> str:
    if not cmdline: return ""
    args = redact_args(cmdline)
    if args: args[0] = os.path.basename(args[0]) or args[0]
    home = os.path.expanduser("~")
    s = " ".join(x.replace(home, "~") for x in args)
    return s if len(s) <= limit else s[: limit - 1] + "…"


# --------------------------------------------------------------------------------------------- categories
CATEGORIES = [
    ("claude", "Claude Code", lambda n, c: n in ("claude", "claude-code") or "@anthropic-ai/claude-code" in c or "/claude-code/" in c or c.startswith("claude ")),
    ("fable", "Fable", lambda n, c: "fable" in n),
    ("gradle", "Gradle", lambda n, c: "gradledaemon" in c or "gradle-launcher" in c or "org.gradle" in c or n == "gradle"),
    ("kotlin", "Kotlin daemon", lambda n, c: "kotlincompiledaemon" in c or "kotlin-daemon" in c),
    ("emulator", "Android emulator", lambda n, c: n.startswith("qemu-system") or n in ("emulator", "emulator64-crash-service") or "/emulator/" in c),
    ("adb", "ADB", lambda n, c: n == "adb"),
    ("java", "Java", lambda n, c: n in ("java", "javaw")),
    ("browser", "Browser", lambda n, c: any(b in n for b in ("chrome", "chromium", "firefox", "brave", "msedge", "opera"))),
    ("docker", "Docker", lambda n, c: n in ("dockerd", "containerd", "docker", "docker-proxy", "runc") or n.startswith("containerd-shim")),
    ("vscode", "VS Code", lambda n, c: n in ("code", "code-oss", "codium") or "/vscode/" in c),
    ("node", "Node.js", lambda n, c: n in ("node", "nodejs", "npm", "npx", "vite", "esbuild")),
    ("python", "Python", lambda n, c: n.startswith("python")),
]
CATEGORY_LABELS = {k: lbl for k, lbl, _ in CATEGORIES}


def categorize(name: str, cmdline: list[str] | None) -> str | None:
    n = (name or "").lower(); c = " ".join(cmdline or []).lower()
    for key, _lbl, fn in CATEGORIES:
        try:
            if fn(n, c): return key
        except Exception:
            pass
    return None


# --------------------------------------------------------------------------------------------- small helpers
from .platform import Platform, get_platform  # noqa: E402
from .platform.base import read_text as _read, to_int as _int, pct as _pct, run_with_timeout  # noqa: E402,F401
from .platform.linux import Hardware  # noqa: E402,F401  (old name of LinuxPlatform; tests build it on a fake /sys root)


class Agg:
    """Per-minute min/avg/max accumulator."""
    def __init__(self): self.n = 0; self.d: dict[str, list] = {}
    def add(self, metrics: dict):
        self.n += 1
        for k, v in metrics.items():
            if v is None: continue
            a = self.d.get(k)
            if a is None: self.d[k] = [v, v, v, 1]
            else:
                a[0] = min(a[0], v); a[1] += v; a[2] = max(a[2], v); a[3] += 1
    def result(self) -> dict:
        return {k: [round(a[0], 3), round(a[1] / a[3], 3), round(a[2], 3)] for k, a in self.d.items()}


# --------------------------------------------------------------------------------------------- monitor
class SystemMonitor:
    def __init__(self, settings, conn_factory, bus=None, alerts=None, hw: Platform | None = None, live_pids=None,
                 interval: float = 1.0, proc_interval: float = 2.0):
        self.s = settings
        self.conn_factory = conn_factory
        self.bus, self.alerts = bus, alerts
        self.hw = hw or get_platform()
        self.live_pids = live_pids or (lambda: {})
        self.interval, self.proc_interval = interval, proc_interval
        self.ring: deque = deque(maxlen=int(RING_SECONDS / interval))
        self.lock = threading.Lock()
        self.latest: dict | None = None
        self.procs: list[dict] = []
        self.procs_ts = 0
        self.storage: dict = {"mounts": [], "devices": [], "ts": None}
        self.gpu: dict = {"devices": [], "processes": []}
        self.battery: dict | None = None
        self.info: dict | None = None
        self.health = {"started_at": None, "last_sample_at": None, "last_proc_at": None, "last_flush_at": None,
                       "errors": 0, "last_error": None, "collect_ms": None, "proc_ms": None}
        self._prev_net = None; self._prev_disk = None; self._prev_t = None
        self._agg = Agg(); self._agg_minute = None
        self._proc_minute: dict[int, dict] = {}
        self._cmd_cache: dict[tuple, tuple] = {}
        self._io_prev: dict[int, tuple] = {}
        self._removable_next = 0.0; self._bad_mounts: dict[str, float] = {}
        self._temps = {"cpu": None, "list": []}
        self._throttle = None
        self._throttle_prev = None
        self._rapl_prev = None
        self._extras_at = -1e9
        self._thermal_extras: dict = {}
        self._cpu_prev: dict[tuple, tuple] = {}
        self._users: dict[int, str] = {}
        self._stop = threading.Event()
        self._thread = None
        self._last_temp = self._last_gpu = self._last_bat = self._last_storage = self._last_proc = self._last_alert = 0.0
        self._last_maint = 0.0
        self._last_storage_saved = 0.0
        self._full_cmd: dict[int, str] = {}

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        self.info = self.hw.system_info()
        psutil.cpu_percent(percpu=True); psutil.cpu_times_percent()
        self.health["started_at"] = int(time.time() * 1000)
        self._maintenance(force=True)
        self._thread = threading.Thread(target=self._run, name="ccc-sysmon", daemon=True); self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread: self._thread.join(timeout=5)
        try: self._flush_minute(final=True)
        except Exception: log.exception("final flush failed")

    @property
    def running(self): return bool(self._thread and self._thread.is_alive())

    def _run(self):
        nxt = time.monotonic()
        while not self._stop.is_set():
            try: self.tick()
            except Exception as e:
                self.health["errors"] += 1; self.health["last_error"] = str(e)[:200]
                log.exception("sysmon tick failed")
            nxt += self.interval
            delay = nxt - time.monotonic()
            if delay < 0: nxt = time.monotonic(); delay = 0
            self._stop.wait(delay)

    # ------------------------------------------------------------------ one tick
    def tick(self, now: float | None = None):
        t0 = time.perf_counter()
        now = now or time.time()
        if now - self._last_temp >= (2 if self.bus is None or self.bus.count() > 0 else 5): self._last_temp = now; self._read_temps()
        if now - self._last_gpu >= 3: self._last_gpu = now; self.gpu = self.hw.gpu()
        if now - self._last_bat >= 30:
            self._last_bat = now; self.battery = self.hw.battery()
            th = self.hw.throttle()
            if th and self._throttle_prev and now > self._throttle_prev[0]:
                dtt = now - self._throttle_prev[0]
                th["core_per_s"] = round(max(0, th["core_events"] - self._throttle_prev[1]["core_events"]) / dtt, 2)
                th["package_per_s"] = round(max(0, th["package_events"] - self._throttle_prev[1]["package_events"]) / dtt, 2)
                th["throttling"] = th["core_per_s"] > 0 or th["package_per_s"] > 0
                p_ = self._throttle_prev[1]
                th["core_time_pct"] = round(min(100.0, max(0, th["core_time_ms"] - p_["core_time_ms"]) / (dtt * 10)), 1)
                th["package_time_pct"] = round(min(100.0, max(0, th["package_time_ms"] - p_["package_time_ms"]) / (dtt * 10)), 1)
            if th: self._throttle_prev = (now, {k: th[k] for k in ("core_events", "package_events", "core_time_ms", "package_time_ms")})
            self._throttle = th
        if now - self._last_storage >= 10: self._last_storage = now; self._read_storage(now)
        snap = self._sample(now)
        with self.lock:
            self.latest = snap; self.ring.append(self._compact(snap))
        self._accumulate(snap)
        self.health["last_sample_at"] = snap["ts"]
        self.health["collect_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        if self.bus: self.bus.publish("system", snap)
        # nobody watching the dashboard -> sample processes less often (history still recorded every minute)
        watching = self.bus is None or self.bus.count() > 0
        if now - self._last_proc >= (self.proc_interval if watching else max(self.proc_interval, 5.0)):
            self._last_proc = now
            p0 = time.perf_counter()
            self._read_procs(now)
            self.health["proc_ms"] = round((time.perf_counter() - p0) * 1000, 1)
            if self.bus: self.bus.publish("procs", {"ts": self.procs_ts, "top_cpu": self.top("cpu", 15), "top_mem": self.top("rss", 15)})
        if now - self._last_alert >= 15 and self.alerts is not None:
            self._last_alert = now
            try: self.alerts.evaluate_system(self, int(now * 1000), ingest_state=getattr(self, 'ingest_state', None))
            except Exception: log.exception("system alert evaluation failed")
        if now - self._last_maint >= 3600: self._maintenance()

    def _read_temps(self):
        lst, cpu = [], None
        try: temps = self.hw.temperatures()
        except Exception: temps = []
        for e in temps:
            chip = e["chip"]
            if e["current"] is None or e["current"] <= 0 or e["current"] > 150: continue
            lst.append({"chip": chip, "label": e["label"], "current": round(e["current"], 1),
                        "high": e["high"] or None, "critical": e["critical"] or None})
            if chip in ("coretemp", "k10temp", "zenpower") and (e["label"].startswith(("Package", "Tctl", "Tdie")) or cpu is None):
                if e["label"].startswith(("Package", "Tctl", "Tdie")) or cpu is None: cpu = round(e["current"], 1)
        cores = [x for x in lst if x["chip"] in ("coretemp", "k10temp") and x["label"].lower().startswith("core")]
        def first(chip_prefix):
            v = next((x["current"] for x in lst if x["chip"].startswith(chip_prefix)), None); return v
        self._temps = {"cpu": cpu, "list": lst, "core_max": max((x["current"] for x in cores), default=None),
                       "cores": [{"label": x["label"], "temp_c": x["current"]} for x in cores],
                       "pch": first("pch"), "acpi": first("acpitz"), "nvme": first("nvme"), "wifi": first("iwlwifi")}
        if time.monotonic() - self._extras_at < 10: return
        self._extras_at = time.monotonic()
        try:
            ex = self.hw.thermal_extras()
            rp = ex.pop("_rapl", None)
            if rp:
                e = _int(_read(rp)); now_m = time.monotonic()
                if e is not None and self._rapl_prev and now_m > self._rapl_prev[1] and e >= self._rapl_prev[0]:
                    ex["package_power_w"] = round((e - self._rapl_prev[0]) / 1e6 / (now_m - self._rapl_prev[1]), 2)
                if e is not None: self._rapl_prev = (e, now_m)
            self._thermal_extras = ex
        except Exception:
            log.exception("thermal extras failed")

    def _sample(self, now) -> dict:
        per = psutil.cpu_percent(percpu=True)
        ct = psutil.cpu_times_percent()
        total = round(sum(per) / len(per), 1) if per else None
        freq = None
        try:
            f = psutil.cpu_freq(); freq = round(f.current) if f else None
        except Exception: pass
        load = list(os.getloadavg()) if hasattr(os, "getloadavg") else [None] * 3
        vm = psutil.virtual_memory(); sw = psutil.swap_memory()
        psi = self.hw.pressure()
        # network
        nets = psutil.net_io_counters(pernic=True); stats = psutil.net_if_stats()
        mono = time.monotonic()
        dt = (mono - self._prev_t) if self._prev_t else None
        if dt is not None and dt < 0.5: dt = None  # too short an interval for a meaningful rate; keep previous counters
        ifaces, rx_t, tx_t = [], 0.0, 0.0
        for name, c in nets.items():
            st = stats.get(name)
            prev = (self._prev_net or {}).get(name)
            rx = tx = None
            if prev and dt and dt > 0:
                rx = max(0.0, (c.bytes_recv - prev.bytes_recv) / dt); tx = max(0.0, (c.bytes_sent - prev.bytes_sent) / dt)
                if name != "lo" and not name.startswith(("docker", "br-", "veth", "virbr")):
                    rx_t += rx; tx_t += tx
            ifaces.append({"name": name, "up": bool(st and st.isup), "speed_mbps": (st.speed if st and st.speed > 0 else None),
                           "mtu": st.mtu if st else None, "rx_bps": rx, "tx_bps": tx, "rx_total": c.bytes_recv, "tx_total": c.bytes_sent,
                           "errors": c.errin + c.errout, "drops": c.dropin + c.dropout,
                           "kind": "loopback" if name == "lo" else "virtual" if name.startswith(("docker", "br-", "veth", "virbr", "tun", "tap")) else "physical"})
        if dt is not None or self._prev_net is None: self._prev_net = nets
        # disk I/O
        disks = []
        rd_t = wr_t = 0.0
        try: dio = psutil.disk_io_counters(perdisk=True) or {}
        except Exception: dio = {}
        for name, c in dio.items():
            if re.search(r"\d$", name) and not name.startswith(("nvme", "mmcblk", "loop")) or re.fullmatch(r"nvme\d+n\d+p\d+|mmcblk\d+p\d+", name):
                continue  # partitions: physical disk totals only
            if name.startswith(("ram", "zram")): continue
            prev = (self._prev_disk or {}).get(name)
            rb = wb = busy = None
            if prev and dt and dt > 0:
                rb = max(0.0, (c.read_bytes - prev.read_bytes) / dt); wb = max(0.0, (c.write_bytes - prev.write_bytes) / dt)
                bt = getattr(c, "busy_time", None); pbt = getattr(prev, "busy_time", None)
                if bt is not None and pbt is not None: busy = min(100.0, max(0.0, (bt - pbt) / (dt * 10)))
                if not name.startswith("loop"): rd_t += rb; wr_t += wb
            if name.startswith("loop") and c.read_bytes == 0 and c.write_bytes == 0: continue
            disks.append({"device": name, "read_bps": rb, "write_bps": wb, "busy_pct": busy, "read_total": c.read_bytes, "write_total": c.write_bytes})
        if dt is not None or self._prev_disk is None:
            self._prev_disk = dio; self._prev_t = mono
        if dt is None and self.latest is not None and self._prev_t is not None:
            # interval too short (ticks bunched up under load): carry the last valid rates forward instead of showing N/A
            prev_if = {i["name"]: i for i in self.latest["net"]["interfaces"]}
            for i in ifaces:
                p_ = prev_if.get(i["name"])
                if p_: i["rx_bps"], i["tx_bps"] = p_["rx_bps"], p_["tx_bps"]
            prev_d = {d["device"]: d for d in self.latest["disk_io"]["devices"]}
            for d in disks:
                p_ = prev_d.get(d["device"])
                if p_: d["read_bps"], d["write_bps"], d["busy_pct"] = p_["read_bps"], p_["write_bps"], p_["busy_pct"]
            net_tot = (self.latest["net"]["rx_bps"], self.latest["net"]["tx_bps"])
            disk_tot = (self.latest["disk_io"]["read_bps"], self.latest["disk_io"]["write_bps"])
        else:
            net_tot = (rx_t, tx_t) if dt else (None, None)
            disk_tot = (rd_t, wr_t) if dt else (None, None)
        gpu0 = next((g for g in self.gpu.get("devices", []) if g.get("utilization") is not None or g.get("temp_c") is not None), None)
        return {
            "ts": int(now * 1000),
            "cpu": {"total": total, "per_core": [round(x, 1) for x in per], "user": ct.user, "system": ct.system, "idle": ct.idle,
                    "iowait": getattr(ct, "iowait", None), "nice": getattr(ct, "nice", None), "steal": getattr(ct, "steal", None),
                    "freq_mhz": freq, "load": [round(x, 2) for x in load], "temp_c": self._temps["cpu"],
                    "throttle": self._throttle},
            "temps": self._temps["list"],
            "thermal": {"cpu_package_c": self._temps["cpu"], "cpu_core_max_c": self._temps.get("core_max"),
                        "cores": self._temps.get("cores", []), "pch_c": self._temps.get("pch"), "acpi_c": self._temps.get("acpi"),
                        "nvme_c": self._temps.get("nvme"), "wifi_c": self._temps.get("wifi"),
                        "throttle": self._throttle, **self._thermal_extras},
            "mem": {"total": vm.total, "available": vm.available, "used": vm.total - vm.available, "free": vm.free,
                    "cached": getattr(vm, "cached", None), "buffers": getattr(vm, "buffers", None), "shared": getattr(vm, "shared", None),
                    "buff_cache": (getattr(vm, "cached", 0) or 0) + (getattr(vm, "buffers", 0) or 0),
                    "percent": _pct(vm.total - vm.available, vm.total),
                    "swap_total": sw.total, "swap_used": sw.used, "swap_free": sw.free, "swap_percent": sw.percent if sw.total else None},
            "pressure": psi,
            "net": {"rx_bps": net_tot[0], "tx_bps": net_tot[1], "interfaces": ifaces},
            "disk_io": {"read_bps": disk_tot[0], "write_bps": disk_tot[1], "devices": disks},
            "gpu": self.gpu, "battery": self.battery,
            "uptime_s": int(now - psutil.boot_time()),
        }

    @staticmethod
    def _compact(s) -> dict:
        g = next((d for d in s["gpu"].get("devices", []) if d.get("utilization") is not None or d.get("temp_c") is not None), {})
        return {"t": s["ts"], "cpu": s["cpu"]["total"], "load1": s["cpu"]["load"][0], "cpu_temp": s["cpu"]["temp_c"],
                "freq": s["cpu"]["freq_mhz"], "cpu_core_max": s["thermal"]["cpu_core_max_c"],
                "pch_temp": s["thermal"]["pch_c"], "acpi_temp": s["thermal"]["acpi_c"], "nvme_temp": s["thermal"]["nvme_c"],
                "wifi_temp": s["thermal"]["wifi_c"], "throttle_pct": (s["thermal"]["throttle"] or {}).get("package_time_pct"),
                "cpu_power": s["thermal"].get("package_power_w"), "user": s["cpu"]["user"], "system": s["cpu"]["system"], "iowait": s["cpu"]["iowait"],
                "mem_pct": s["mem"]["percent"], "mem_used": s["mem"]["used"], "swap_pct": s["mem"]["swap_percent"],
                "net_rx": s["net"]["rx_bps"], "net_tx": s["net"]["tx_bps"],
                "disk_read": s["disk_io"]["read_bps"], "disk_write": s["disk_io"]["write_bps"],
                "gpu_util": g.get("utilization"), "gpu_mem_pct": _pct(g.get("vram_used") or 0, g.get("vram_total")) if g.get("vram_total") else None,
                "gpu_temp": g.get("temp_c"), "gpu_power": g.get("power_w"),
                "battery_pct": (s["battery"] or {}).get("percent"), "psi_mem": s["pressure"].get("memory_some_avg10")}

    # ------------------------------------------------------------------ storage
    def _read_storage(self, now):
        try: parts = psutil.disk_partitions(all=False)
        except Exception: parts = []
        devices = self.hw.block_devices()
        removable = {d["name"] for d in devices if d["removable"]}
        do_removable = now >= self._removable_next
        if do_removable: self._removable_next = now + 60
        prev = {m["mountpoint"]: m for m in self.storage.get("mounts", [])}
        mounts, seen = [], set()
        for p in parts:
            if p.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay") or p.mountpoint.startswith(("/snap", "/proc", "/sys")): continue
            if p.mountpoint in seen: continue
            seen.add(p.mountpoint)
            base = re.sub(r"(p?\d+)$", "", os.path.basename(p.device)) if not os.path.basename(p.device).startswith("loop") else os.path.basename(p.device)
            is_rem = base in removable or os.path.basename(p.device) in removable
            m = {"device": p.device, "mountpoint": p.mountpoint, "fstype": p.fstype, "readonly": "ro" in p.opts.split(","),
                 "removable": is_rem, "loop": "loop" in p.device, "disk": base, "total": None, "used": None, "free": None, "percent": None,
                 "status": "ok", "note": None}
            if self._bad_mounts.get(p.mountpoint, 0) > now:
                m.update(status="skipped", note="statvfs timed out recently; skipped for 10 minutes to avoid stressing the device")
            elif is_rem and not do_removable and p.mountpoint in prev:
                old = prev[p.mountpoint]; m.update({k: old.get(k) for k in ("total", "used", "free", "percent", "status", "note")})
            else:
                ok, u = run_with_timeout(lambda mp=p.mountpoint: psutil.disk_usage(mp), 2.0)
                if ok:
                    m.update(total=u.total, used=u.used, free=u.free, percent=u.percent)
                    if is_rem: m["note"] = "Removable: capacity polled every 60 s via statvfs only (no reads of file data)."
                else:
                    m.update(status="error", note=f"capacity unavailable: {type(u).__name__}")
                    if isinstance(u, TimeoutError): self._bad_mounts[p.mountpoint] = now + 600
            mounts.append(m)
        self.storage = {"mounts": mounts, "devices": devices, "ts": int(now * 1000)}
        # capacity history: every 10 minutes
        if int(now) // 600 != int(self._last_storage_saved) // 600:
            self._last_storage_saved = now
            ts = int(now // 600 * 600 * 1000)
            try:
                c = self.conn_factory()
                try:
                    for m in mounts:
                        if m["total"] is not None:
                            c.execute("INSERT OR REPLACE INTO disk_usage_samples VALUES(?,?,?,?,?,?,?)",
                                      (ts, m["mountpoint"], m["device"], m["fstype"], m["total"], m["used"], m["free"]))
                finally: c.close()
            except Exception: log.exception("storage sample write failed")

    # ------------------------------------------------------------------ processes
    def _read_procs(self, now):
        """Process table: the platform returns raw records (Linux: one /proc/<pid>/stat read each); CPU %, I/O rates,
        categories and redacted command summaries are derived here, identically on every OS."""
        total_mem = psutil.virtual_memory().total
        ncpu = psutil.cpu_count() or 1
        gpu_mem = {p["pid"]: p["gpu_mem"] for p in self.gpu.get("processes", [])}
        live = self.live_pids() or {}
        out, alive, full_map, cpu_prev = [], set(), {}, {}
        for r in self.hw.list_processes(now):
            pid, comm, cmd = r["pid"], r["name"], r["cmd"]
            start_key = r.get("start_key", r["start"])
            ct = r["start"]
            alive.add(pid)
            key = (pid, start_key)
            cached = self._cmd_cache.get(key)
            if cached is None:
                name = comm
                if cmd and len(comm) >= 15:
                    b = os.path.basename(cmd[0])
                    if b.startswith(comm): name = b
                cat = categorize(name, cmd)
                cached = (command_summary(cmd, 160), command_summary(cmd, 1000), cat, name)
                self._cmd_cache[key] = cached
            summary, full, cat, name = cached
            full_map[pid] = full
            if pid in live: cat = "claude"
            cpu = None
            if r["cpu_s"] is not None:
                prev = self._cpu_prev.get(key)
                if prev is not None and now > prev[1]:
                    cpu = max(0.0, (r["cpu_s"] - prev[0]) / (now - prev[1]) * 100)
                cpu_prev[key] = (r["cpu_s"], now)
            rd = wr = None
            if r["io"]:
                rb, wb = r["io"]
                pio = self._io_prev.get(pid)
                if pio and now > pio[2]:
                    rd = max(0.0, (rb - pio[0]) / (now - pio[2])); wr = max(0.0, (wb - pio[1]) / (now - pio[2]))
                self._io_prev[pid] = (rb, wb, now)
            rss = r["rss"]
            out.append({"pid": pid, "ppid": r["ppid"], "name": name or "?", "user": r["user"],
                        "status": r["status"], "cpu": round(cpu, 1) if cpu is not None else None,
                        "cpu_norm": round(cpu / ncpu, 2) if cpu is not None else None,
                        "rss": rss, "mem_pct": _pct(rss, total_mem),
                        "threads": r["threads"], "started": int(ct * 1000),
                        "running_s": int(now - ct), "command": summary, "category": cat,
                        "category_label": CATEGORY_LABELS.get(cat) if cat else None,
                        "claude_session": live.get(pid) if isinstance(live, dict) else None,
                        "io_read_bps": rd, "io_write_bps": wr, "gpu_mem": gpu_mem.get(pid)})
        self._cpu_prev = cpu_prev
        # prune caches of dead processes
        if len(self._cmd_cache) > len(alive) * 2 + 100:
            self._cmd_cache = {k: v for k, v in self._cmd_cache.items() if k[0] in alive}
        self._io_prev = {k: v for k, v in self._io_prev.items() if k in alive}
        self._full_cmd = full_map
        with self.lock:
            self.procs = out; self.procs_ts = int(now * 1000)
        self.health["last_proc_at"] = self.procs_ts
        # per-minute process accumulation (for process history)
        for pp in out:
            if (pp["cpu"] or 0) < 0.5 and (pp["rss"] or 0) < 200 * 1048576: continue
            a = self._proc_minute.get(pp["pid"])
            if a is None:
                self._proc_minute[pp["pid"]] = {"name": pp["name"], "category": pp["category"], "cpu_sum": pp["cpu"] or 0, "n": 1,
                                                "cpu_max": pp["cpu"] or 0, "rss_max": pp["rss"] or 0, "gpu_mem": pp["gpu_mem"]}
            else:
                a["cpu_sum"] += pp["cpu"] or 0; a["n"] += 1; a["cpu_max"] = max(a["cpu_max"], pp["cpu"] or 0)
                a["rss_max"] = max(a["rss_max"], pp["rss"] or 0)
                if pp["gpu_mem"]: a["gpu_mem"] = max(a["gpu_mem"] or 0, pp["gpu_mem"])

    def top(self, key="cpu", n=10, procs=None):
        procs = self.procs if procs is None else procs
        k = {"cpu": "cpu", "rss": "rss", "mem": "rss", "gpu": "gpu_mem", "io": "_io"}.get(key, "cpu")
        def val(p):
            if k == "_io": return (p["io_read_bps"] or 0) + (p["io_write_bps"] or 0)
            return p.get(k) or 0
        return sorted(procs, key=val, reverse=True)[:n]

    def process_detail(self, pid: int) -> dict | None:
        with self.lock:
            p = next((x for x in self.procs if x["pid"] == pid), None)
        if p is None: return None
        d = dict(p)
        d["command_full"] = getattr(self, "_full_cmd", {}).get(pid)
        try:
            pr = psutil.Process(pid)
            with pr.oneshot():
                if hasattr(pr, "uids") and hasattr(os, "getuid"): mi = pr.memory_full_info() if pr.uids().real == os.getuid() else pr.memory_info()
                else:   # Windows: try the full info, fall back when access is denied
                    try: mi = pr.memory_full_info()
                    except psutil.AccessDenied: mi = pr.memory_info()
                d["memory"] = {k: getattr(mi, k) for k in ("rss", "vms", "shared", "uss", "pss", "swap") if hasattr(mi, k)}
                d["nice"] = pr.nice()
                try: d["num_fds"] = pr.num_fds()
                except (psutil.Error, AttributeError): d["num_fds"] = None     # no file-descriptor count on Windows
                ct = pr.cpu_times(); d["cpu_times"] = {"user": ct.user, "system": ct.system}
                try: d["cwd"] = redact_args([pr.cwd()])[0].replace(os.path.expanduser("~"), "~", 1)
                except psutil.Error: d["cwd"] = None
                names = {x["pid"]: x["name"] for x in self.procs}
                d["children"] = [{"pid": c.pid, "name": names.get(c.pid)} for c in pr.children()][:50]
        except psutil.Error:
            pass
        d["history"] = self.process_history(name=p["name"], hours=6)
        return d

    # ------------------------------------------------------------------ minute aggregation / persistence
    def _accumulate(self, snap):
        minute = snap["ts"] // MIN * MIN
        if self._agg_minute is None: self._agg_minute = minute
        if minute != self._agg_minute:
            self._flush_minute()
            self._agg_minute = minute
        c = self._compact(snap); c.pop("t", None)
        self._agg.add(c)

    def _flush_minute(self, final=False):
        if self._agg.n == 0 or self._agg_minute is None: return
        ts, agg, procs = self._agg_minute, self._agg, self._proc_minute
        self._agg = Agg(); self._proc_minute = {}
        if final and agg.n < 5: return
        rows = sorted(procs.items(), key=lambda kv: kv[1]["cpu_sum"] / kv[1]["n"], reverse=True)[:10]
        rows += [kv for kv in sorted(procs.items(), key=lambda kv: kv[1]["rss_max"], reverse=True)[:10] if kv not in rows]
        c = self.conn_factory()
        try:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT OR REPLACE INTO sys_minute VALUES(?,?,?)", (ts, agg.n, json.dumps(agg.result(), separators=(",", ":"))))
            for pid, a in rows:
                c.execute("INSERT OR REPLACE INTO proc_minute VALUES(?,?,?,?,?,?,?,?)",
                          (ts, pid, a["name"], a["category"], round(a["cpu_sum"] / a["n"], 2), a["cpu_max"], a["rss_max"], a["gpu_mem"]))
            c.execute("COMMIT")
        except Exception:
            try: c.execute("ROLLBACK")
            except Exception: pass
            log.exception("minute flush failed")
        finally: c.close()
        self.health["last_flush_at"] = int(time.time() * 1000)
        if ts // HOUR != (ts + MIN) // HOUR:  # the minute that just closed ended an hour
            self.rollup_hours()

    def rollup_hours(self, now_ms=None):
        now_ms = now_ms or int(time.time() * 1000)
        cur_h = now_ms // HOUR * HOUR
        c = self.conn_factory()
        try:
            last = c.execute("SELECT MAX(ts_ms) FROM sys_hourly").fetchone()[0]
            start = (last + HOUR) if last is not None else (c.execute("SELECT MIN(ts_ms) FROM sys_minute").fetchone()[0] or cur_h) // HOUR * HOUR
            h = start
            while h < cur_h:
                rows = c.execute("SELECT n, metrics_json FROM sys_minute WHERE ts_ms>=? AND ts_ms<?", (h, h + HOUR)).fetchall()
                if rows:
                    acc: dict[str, list] = {}; n = 0
                    for r in rows:
                        n += r[0]
                        for k, (mn, av, mx) in json.loads(r[1]).items():
                            a = acc.setdefault(k, [mn, 0.0, mx, 0])
                            a[0] = min(a[0], mn); a[2] = max(a[2], mx); a[1] += av * r[0]; a[3] += r[0]
                    res = {k: [a[0], round(a[1] / a[3], 3) if a[3] else None, a[2]] for k, a in acc.items()}
                    c.execute("INSERT OR REPLACE INTO sys_hourly VALUES(?,?,?)", (h, n, json.dumps(res, separators=(",", ":"))))
                h += HOUR
        finally: c.close()

    def _maintenance(self, force=False):
        self._last_maint = time.time()
        try:
            self.rollup_hours()
            now = int(time.time() * 1000)
            c = self.conn_factory()
            try:
                md = max(1, int(getattr(self.s, "sys_minute_retention_days", 14)))
                hd = max(1, int(getattr(self.s, "sys_hourly_retention_days", 365)))
                pd = max(1, int(getattr(self.s, "proc_retention_days", 7)))
                c.execute("DELETE FROM sys_minute WHERE ts_ms<?", (now - md * 86_400_000,))
                c.execute("DELETE FROM sys_hourly WHERE ts_ms<?", (now - hd * 86_400_000,))
                c.execute("DELETE FROM proc_minute WHERE ts_ms<?", (now - pd * 86_400_000,))
                c.execute("DELETE FROM disk_usage_samples WHERE ts_ms<?", (now - hd * 86_400_000,))
            finally: c.close()
        except Exception:
            log.exception("sysmon maintenance failed")

    # ------------------------------------------------------------------ read API
    def snapshot(self) -> dict:
        with self.lock: latest = self.latest
        return {"latest": latest, "storage": self.storage, "info": self._info_live(), "health": self.status()}

    def _info_live(self):
        info = dict(self.info or {})
        info["uptime_s"] = int(time.time() - psutil.boot_time())
        return info

    def status(self) -> dict:
        now = int(time.time() * 1000)
        last = self.health["last_sample_at"]
        return {**self.health, "running": self.running, "interval_s": self.interval, "proc_interval_s": self.proc_interval,
                "stale": last is None or now - last > 5000, "ring_points": len(self.ring)}

    def ring_series(self, seconds: int = 300) -> list[dict]:
        cut = int(time.time() * 1000) - seconds * 1000
        with self.lock: return [p for p in self.ring if p["t"] >= cut]

    def history(self, t0: int, t1: int, metrics: list[str], max_points: int = 400) -> dict:
        span = t1 - t0
        if span <= RING_SECONDS * 1000 and t0 >= int(time.time() * 1000) - RING_SECONDS * 1000 - 5000:
            pts = [p for p in self.ring_series(RING_SECONDS) if t0 <= p["t"] <= t1]
            series = [{"t": p["t"], **{m: p.get(m) for m in metrics}} for p in pts]
            source, res = "ring_1s", 1000
            stats = self._stats_from_points(series, metrics)
        else:
            md = max(1, int(getattr(self.s, "sys_minute_retention_days", 14)))
            use_minute = t0 >= int(time.time() * 1000) - md * 86_400_000 and span <= 3 * 86_400_000
            table, res = ("sys_minute", MIN) if use_minute else ("sys_hourly", HOUR)
            c = self.conn_factory()
            try:
                rows = c.execute(f"SELECT ts_ms, n, metrics_json FROM {table} WHERE ts_ms>=? AND ts_ms<=? ORDER BY ts_ms", (t0, t1)).fetchall()
            finally: c.close()
            bucket = max(res, (span // max_points) // res * res)
            buckets: dict[int, dict] = {}
            stats: dict[str, dict] = {m: {"min": None, "max": None, "sum": 0.0, "n": 0, "peak_t": None} for m in metrics}
            for ts, n, mj in rows:
                d = json.loads(mj); b = ts // bucket * bucket
                bb = buckets.setdefault(b, {})
                for m in metrics:
                    v = d.get(m)
                    if not v: continue
                    mn, av, mx = v
                    x = bb.setdefault(m, [mn, 0.0, mx, 0]); x[0] = min(x[0], mn); x[2] = max(x[2], mx); x[1] += av * n; x[3] += n
                    s = stats[m]
                    s["min"] = mn if s["min"] is None else min(s["min"], mn)
                    if s["max"] is None or mx > s["max"]: s["max"] = mx; s["peak_t"] = ts
                    s["sum"] += av * n; s["n"] += n
            series = []
            for b in sorted(buckets):
                pt = {"t": b}
                for m in metrics:
                    x = buckets[b].get(m)
                    pt[m] = round(x[1] / x[3], 3) if x and x[3] else None
                    pt[m + "_min"] = x[0] if x else None; pt[m + "_max"] = x[2] if x else None
                series.append(pt)
            for m, s in stats.items():
                s["avg"] = round(s["sum"] / s["n"], 3) if s["n"] else None; s.pop("sum"); s.pop("n")
            source, res = table, bucket
        return {"from": t0, "to": t1, "source": source, "resolution_ms": res, "metrics": metrics, "series": series, "stats": stats}

    @staticmethod
    def _stats_from_points(series, metrics):
        out = {}
        for m in metrics:
            vals = [(p["t"], p[m]) for p in series if p.get(m) is not None]
            if not vals: out[m] = {"min": None, "max": None, "avg": None, "peak_t": None}; continue
            pk = max(vals, key=lambda x: x[1])
            out[m] = {"min": min(v for _, v in vals), "max": pk[1], "avg": round(sum(v for _, v in vals) / len(vals), 3), "peak_t": pk[0]}
        return out

    def process_history(self, name: str | None = None, hours: int = 24, limit: int = 15, t0: int | None = None, t1: int | None = None) -> dict:
        t1 = t1 or int(time.time() * 1000) + 1
        t0 = t0 if t0 is not None else t1 - hours * HOUR
        c = self.conn_factory()
        try:
            top = [dict(r) for r in c.execute(
                "SELECT name, category, COUNT(DISTINCT ts_ms) minutes, ROUND(SUM(cpu_avg)/COUNT(DISTINCT ts_ms),2) cpu_avg_when_seen, "
                "MAX(cpu_max) cpu_peak, MAX(rss_max) rss_peak, MAX(gpu_mem) gpu_mem_peak FROM proc_minute WHERE ts_ms>=? AND ts_ms<? "
                "GROUP BY name ORDER BY SUM(cpu_avg) DESC LIMIT ?", (t0, t1, limit))]
            series = []
            if name:
                series = [dict(r) for r in c.execute(
                    "SELECT ts_ms t, ROUND(SUM(cpu_avg),2) cpu, SUM(rss_max) rss FROM proc_minute WHERE name=? AND ts_ms>=? AND ts_ms<? "
                    "GROUP BY ts_ms ORDER BY ts_ms", (name, t0, t1))]
        finally: c.close()
        return {"hours": hours, "from": t0, "to": t1, "top": top, "name": name, "series": series,
                "note": "Per-minute top-10 processes by CPU and by RAM are stored (processes using <0.5% CPU and <200 MB are not tracked)."}

    def storage_history(self, days: int = 30) -> list[dict]:
        t0 = int(time.time() * 1000) - days * 86_400_000
        c = self.conn_factory()
        try:
            return [dict(r) for r in c.execute(
                "SELECT ts_ms t, mountpoint, total, used, free FROM disk_usage_samples WHERE ts_ms>=? ORDER BY ts_ms", (t0,))]
        finally: c.close()

    def export_rows(self, t0: int, t1: int) -> list[dict]:
        c = self.conn_factory()
        try:
            rows = c.execute("SELECT ts_ms, n, metrics_json FROM sys_minute WHERE ts_ms>=? AND ts_ms<=? ORDER BY ts_ms", (t0, t1)).fetchall()
        finally: c.close()
        out = []
        for ts, n, mj in rows:
            r = {"minute_utc_ms": ts, "samples": n}
            for k, (mn, av, mx) in sorted(json.loads(mj).items()):
                r[f"{k}_min"] = mn; r[f"{k}_avg"] = av; r[f"{k}_max"] = mx
            out.append(r)
        return out

    def window_avg(self, metric: str, seconds: int) -> tuple[float | None, int]:
        pts = [p.get(metric) for p in self.ring_series(seconds) if p.get(metric) is not None]
        return (sum(pts) / len(pts) if pts else None), len(pts)
