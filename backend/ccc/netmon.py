"""Network monitoring for the phone app's Network tab.

What this machine can see on its own (no router access, no root):
  * its Wi-Fi link (SSID, band, channel, signal, link rate) from `iw`
  * its own data usage, from kernel interface counters, kept per local hour so it survives restarts
  * which of its own processes move data, from per-socket TCP byte counters (`ss -ti`); UDP/QUIC is invisible there
  * which devices are on the LAN right now: one empty UDP datagram per address makes the kernel ARP for it, then
    the neighbour table says who answered. Names come from unicast mDNS where a device answers it, vendors from the
    local OUI list shipped with nmap / arp-scan.
  * connection quality: ping to the gateway and to 1.1.1.1

Per-device data usage for other devices is NOT visible from a Wi-Fi client; only the router counts that.
"""
from __future__ import annotations

import ipaddress, logging, os, re, shutil, socket, struct, subprocess, threading, time
from collections import deque

import psutil

from .platform import get_platform
from .platform.base import run_cmd
from .platform.linux import (which, parse_iw_link, parse_ping, parse_ss, parse_neigh, owner_label, user_name)  # noqa: F401  (parsers live with the Linux collector)

log = logging.getLogger("ccc.netmon")

INET_TARGET = "1.1.1.1"
VIRTUAL_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "tailscale", "wg", "zt",
                    # Windows / macOS virtual adapters (compared case-insensitively)
                    "vethernet", "isatap", "teredo", "bluetooth", "utun", "awdl", "llw", "bridge", "gif", "stf", "anpi", "vmnet", "ap1")
# Container bridges: their traffic also crosses the physical interface (NAT), so they are recorded for
# attribution ("how much went to Docker containers") but never added to totals.
CONTAINER_PREFIXES = ("docker", "br-")
GB = 1_000_000_000          # ISPs count decimal gigabytes
HOUR_MS = 3_600_000
OUI_FILES = ("/usr/share/nmap/nmap-mac-prefixes", "/usr/share/arp-scan/ieee-oui.txt", "/usr/share/ieee-data/oui.txt")
SBIN = os.pathsep.join(("/usr/sbin", "/sbin", "/usr/bin", "/bin"))


run = run_cmd


def is_physical(name: str) -> bool:
    return not name.lower().startswith(VIRTUAL_PREFIXES)


def is_container_bridge(name: str) -> bool:
    return name.lower().startswith(CONTAINER_PREFIXES)


def cycle_bounds(now: float, billing_day: int) -> tuple[int, int]:
    """(start, end) epoch ms of the billing cycle containing `now`: local midnight on `billing_day` of the month."""
    lt = time.localtime(now)
    y, m = lt.tm_year, lt.tm_mon
    if lt.tm_mday < billing_day: m -= 1
    if m < 1: y, m = y - 1, 12
    start = time.mktime((y, m, billing_day, 0, 0, 0, 0, 0, -1))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    end = time.mktime((ny, nm, billing_day, 0, 0, 0, 0, 0, -1))
    return int(start * 1000), int(end * 1000)


def local_hour_ms(ts: float) -> int:
    lt = time.localtime(ts)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, lt.tm_hour, 0, 0, 0, 0, -1)) * 1000)


def local_day(ts_ms: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts_ms / 1000))


def local_midnight_ms(ts: float, days_back: int = 0) -> int:
    lt = time.localtime(ts)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - days_back, 0, 0, 0, 0, 0, -1)) * 1000)


def desktop_notify(title: str, severity: str = "normal"):
    """Desktop notification on the laptop, even if dashboard notifications are off (the user asked for this one)."""
    get_platform().notify("Data usage", title, severity, icon="network-wireless")


# ------------------------------------------------------------------------------------------------ parsers
def private_mac(mac: str) -> bool:
    """Locally administered address: phones and laptops use these as per-network 'private' MACs."""
    try: return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError: return False


_oui_cache: dict[str, str | None] = {}


def vendor_for(mac: str, files=OUI_FILES) -> str | None:
    if private_mac(mac): return None
    pfx = mac.replace(":", "").upper()[:6]
    if pfx in _oui_cache: return _oui_cache[pfx]
    found = None
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line[:6].upper() == pfx and len(line) > 7:
                        found = line[7:].strip() or None; break
        except OSError:
            continue
        if found: break
    _oui_cache[pfx] = found
    return found


def mdns_name(ip: str, timeout: float = 0.8) -> str | None:
    """Ask the device itself (unicast mDNS reverse lookup). Many phones, Macs and printers answer; IoT often doesn't."""
    name = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
    q = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", 12, 0x8001)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout); s.sendto(q, (ip, 5353))
        data, _ = s.recvfrom(4096)
        return parse_mdns_ptr(data)
    except OSError:
        return None
    finally:
        s.close()


def parse_mdns_ptr(data: bytes) -> str | None:
    def read_name(off, depth=0):
        labels = []
        while off < len(data) and depth < 10:
            n = data[off]
            if n == 0: return labels, off + 1
            if n & 0xC0 == 0xC0:
                if off + 1 >= len(data): return labels, off + 2
                ptr = ((n & 0x3F) << 8) | data[off + 1]
                sub, _ = read_name(ptr, depth + 1)
                return labels + sub, off + 2
            labels.append(data[off + 1: off + 1 + n].decode("utf-8", "replace")); off += 1 + n
        return labels, off
    try:
        if len(data) < 12: return None
        qd, an = struct.unpack(">HH", data[4:8])
        off = 12
        for _ in range(qd):
            _, off = read_name(off); off += 4
        for _ in range(an):
            _, off = read_name(off)
            typ, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10]); off += 10
            if typ == 12:
                labels, _ = read_name(off)
                if labels and labels[-1] == "local": labels = labels[:-1]
                nm = ".".join(labels).strip()
                return nm[:63] or None
            off += rdlen
    except (struct.error, IndexError):
        return None
    return None


# ------------------------------------------------------------------------------------------------ monitor
class NetMonitor:
    APPS_EVERY, LINK_EVERY, ACCOUNT_EVERY, SCAN_EVERY = 10, 30, 60, 300

    def __init__(self, conn_factory, sysmon=None, runner=run, counters=None, boot_time=None, mdns=mdns_name, sweep=True,
                 settings=None, alerts=None, notify=None, platform=None):
        self.plat = platform or get_platform()
        self.conn_factory = conn_factory
        self.s = settings
        self.alerts = alerts
        self.notify = notify if notify is not None else desktop_notify
        self.sysmon = sysmon
        self.run = runner
        self.counters = counters or (lambda: psutil.net_io_counters(pernic=True))
        self.boot_time = boot_time or psutil.boot_time
        self.mdns = mdns
        self.sweep_enabled = sweep
        self.lock = threading.Lock()
        self.wifi: dict = {"connected": False}
        self.quality: deque = deque(maxlen=240)          # 2 h at 30 s
        self.apps_now: list[dict] = []
        self._ss_prev: dict | None = None
        self._ss_t = None
        self._apps_pending: dict[tuple, list[int]] = {}
        self._ctr: dict[str, tuple] = {}
        self._ctr_loaded = False
        self.scan: dict = {"at": None, "ms": None, "subnet": None, "online": [], "error": None}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last = {"apps": -1e9, "link": -1e9, "account": -1e9, "maint": -1e9}
        self.health = {"errors": 0, "last_error": None}

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        for fn, name in ((self._loop, "ccc-netmon"), (self._scan_loop, "ccc-lanscan")):
            t = threading.Thread(target=fn, name=name, daemon=True); t.start(); self._threads.append(t)

    def stop(self):
        self._stop.set()
        for t in self._threads: t.join(timeout=12)
        try: self.account(time.time()); self._flush_apps()
        except Exception: log.exception("final network flush failed")

    def _loop(self):
        while not self._stop.is_set():
            try: self.tick(time.time())
            except Exception as e:
                self.health["errors"] += 1; self.health["last_error"] = str(e)[:200]; log.exception("netmon tick failed")
            self._stop.wait(2)

    def _scan_loop(self):
        self._stop.wait(5)
        while not self._stop.is_set():
            try: self.scan_lan(time.time())
            except Exception as e:
                self.scan["error"] = str(e)[:200]; log.exception("LAN scan failed")
            self._stop.wait(self.SCAN_EVERY)

    def tick(self, now: float):
        mono = time.monotonic()
        if mono - self._last["apps"] >= self.APPS_EVERY: self._last["apps"] = mono; self.sample_apps(now)
        if mono - self._last["link"] >= self.LINK_EVERY: self._last["link"] = mono; self.sample_link(now)
        if mono - self._last["account"] >= self.ACCOUNT_EVERY:
            self._last["account"] = mono; self.account(now); self._flush_apps()
            try: self.check_cap(now)
            except Exception: log.exception("data cap check failed")
        if mono - self._last["maint"] >= 6 * 3600: self._last["maint"] = mono; self.maintenance(now)

    # ------------------------------------------------------------------ interfaces
    def wifi_iface(self) -> str | None:
        return self.plat.wifi_iface()

    def lan_iface(self) -> tuple[str | None, str | None, str | None]:
        """(interface, own IPv4, gateway) of the default route."""
        dev, gw = self.plat.default_route(self.run)
        if not dev: return None, None, None
        ip = next((a.address for a in psutil.net_if_addrs().get(dev, []) if a.family == socket.AF_INET), None)
        return dev, ip, gw

    # ------------------------------------------------------------------ Wi-Fi link + quality
    def sample_link(self, now: float):
        wif = self.wifi_iface()
        info = self.plat.wifi_link(wif, self.run)
        info["iface"] = wif
        dev, ip, gw = self.lan_iface()
        info.update({"ip": ip, "gateway": gw, "route_iface": dev})
        gw_ms = gw_loss = in_ms = in_loss = None
        if gw: gw_ms, gw_loss = self.plat.ping(gw, self.run)
        if dev: in_ms, in_loss = self.plat.ping(INET_TARGET, self.run)
        q = {"t": int(now * 1000), "gw_ms": gw_ms, "gw_loss": gw_loss, "inet_ms": in_ms,
             "inet_loss": in_loss if dev else 100.0, "signal_dbm": info.get("signal_dbm")}
        with self.lock:
            self.wifi = info; self.quality.append(q)
        c = self.conn_factory()
        try:
            c.execute("INSERT OR REPLACE INTO net_quality VALUES(?,?,?,?,?,?)",
                      (q["t"], gw_ms, gw_loss, in_ms, q["inet_loss"], q["signal_dbm"]))
        finally: c.close()

    # ------------------------------------------------------------------ data usage accounting
    def account(self, now: float):
        c = self.conn_factory()
        try:
            boot = int(self.boot_time())
            if not self._ctr_loaded:
                self._ctr = {r["iface"]: (r["boot_s"], r["rx"], r["tx"]) for r in c.execute("SELECT * FROM net_counter_state")}
                self._ctr_loaded = True
                self._backfill_existing(c, boot)
            hour = local_hour_ms(now)
            for iface, ctr in self.counters().items():
                if not (is_physical(iface) or is_container_bridge(iface)): continue
                rx, tx = int(ctr.bytes_recv), int(ctr.bytes_sent)
                prev = self._ctr.get(iface)
                drx = dtx = 0
                if prev is None and (rx or tx):
                    # first time this interface is seen: what it moved since boot happened before tracking
                    c.execute("INSERT OR IGNORE INTO net_usage_backfill VALUES(?,?,?,?,?)", (iface, boot * 1000, int(now * 1000), rx, tx))
                if prev is not None:
                    if abs(prev[0] - boot) <= 5 and rx >= prev[1] and tx >= prev[2]:
                        drx, dtx = rx - prev[1], tx - prev[2]
                    else:   # rebooted (or counters reset): everything since boot is new
                        drx, dtx = rx, tx
                self._ctr[iface] = (boot, rx, tx)
                c.execute("INSERT INTO net_counter_state VALUES(?,?,?,?) ON CONFLICT(iface) DO UPDATE SET boot_s=excluded.boot_s, rx=excluded.rx, tx=excluded.tx",
                          (iface, boot, rx, tx))
                if drx or dtx:
                    c.execute("INSERT INTO net_usage_hourly VALUES(?,?,?,?) ON CONFLICT(hour_ms, iface) DO UPDATE SET rx=rx+excluded.rx, tx=tx+excluded.tx",
                              (hour, iface, drx, dtx))
        finally: c.close()

    def _backfill_existing(self, c, boot: int):
        """Tracking began before backfill existed: rebuild 'since boot, before tracking' = counters - tracked."""
        if c.execute("SELECT 1 FROM net_usage_backfill LIMIT 1").fetchone(): return
        for iface, (b, rx, tx) in self._ctr.items():
            if abs(b - boot) > 5: continue
            r = c.execute("SELECT MIN(hour_ms) h, SUM(rx) rx, SUM(tx) tx FROM net_usage_hourly WHERE iface=? AND hour_ms>=?",
                          (iface, b * 1000 - HOUR_MS)).fetchone()
            if r["h"] is None: continue
            brx, btx = rx - (r["rx"] or 0), tx - (r["tx"] or 0)
            if brx > 0 or btx > 0:
                c.execute("INSERT OR IGNORE INTO net_usage_backfill VALUES(?,?,?,?,?)", (iface, b * 1000, r["h"], max(0, brx), max(0, btx)))

    def usage(self, now: float, days: int = 30) -> dict:
        t0 = local_midnight_ms(now, days - 1)
        c = self.conn_factory()
        try:
            phys = self._physical_ifaces(c)
            q = ",".join("?" * len(phys)) or "''"
            rows = c.execute(f"SELECT hour_ms, SUM(rx) rx, SUM(tx) tx FROM net_usage_hourly WHERE hour_ms>=? AND iface IN ({q}) GROUP BY hour_ms ORDER BY hour_ms", (t0, *phys)).fetchall()
            ifs = c.execute("SELECT iface, SUM(rx) rx, SUM(tx) tx FROM net_usage_hourly WHERE hour_ms>=? GROUP BY iface ORDER BY SUM(rx)+SUM(tx) DESC", (t0,)).fetchall()
            first = c.execute(f"SELECT MIN(hour_ms) FROM net_usage_hourly WHERE iface IN ({q})", phys).fetchone()[0]
        finally: c.close()
        by_day: dict[str, list[int]] = {}
        for i in range(days - 1, -1, -1): by_day[local_day(local_midnight_ms(now, i))] = [0, 0]
        today0 = local_midnight_ms(now)
        hours = {}
        for r in rows:
            d = by_day.setdefault(local_day(r["hour_ms"]), [0, 0]); d[0] += r["rx"]; d[1] += r["tx"]
            if r["hour_ms"] >= today0: hours[r["hour_ms"]] = (r["rx"], r["tx"])
        dl = [{"day": k, "rx": v[0], "tx": v[1]} for k, v in by_day.items()]
        def tot(n):
            sel = dl[-n:]; return {"rx": sum(x["rx"] for x in sel), "tx": sum(x["tx"] for x in sel)}
        cur_hour = local_hour_ms(now)
        hl = []
        h = today0
        while h <= cur_hour:
            rx, tx = hours.get(h, (0, 0)); hl.append({"hour_ms": h, "rx": rx, "tx": tx})
            h = local_hour_ms(h / 1000 + 3600 + 60)   # +1 h (DST safe)
        return {"today": tot(1), "yesterday": {"rx": dl[-2]["rx"], "tx": dl[-2]["tx"]} if len(dl) > 1 else None,
                "week": tot(7), "month": tot(30), "days": dl, "hours": hl, "tracking_since": first,
                "interfaces": [{"iface": r["iface"], "rx": r["rx"], "tx": r["tx"], "counted": is_physical(r["iface"])} for r in ifs]}

    @staticmethod
    def _physical_ifaces(c) -> list[str]:
        return [r[0] for r in c.execute("SELECT DISTINCT iface FROM net_usage_hourly UNION SELECT DISTINCT iface FROM net_usage_backfill") if is_physical(r[0])]

    # ------------------------------------------------------------------ billing cycle / data cap
    def cycle(self, now: float) -> dict:
        cap = float(getattr(self.s, "data_cap_gb", 0) or 0); alert = float(getattr(self.s, "data_alert_gb", 0) or 0)   # 0 = off
        bday = int(getattr(self.s, "billing_day", 1))
        start, end = cycle_bounds(now, bday)
        ms = int(now * 1000)
        c = self.conn_factory()
        try:
            rows = c.execute("SELECT iface, SUM(rx) rx, SUM(tx) tx FROM net_usage_hourly WHERE hour_ms>=? GROUP BY iface", (start,)).fetchall()
            daily = c.execute("SELECT hour_ms, iface, rx, tx FROM net_usage_hourly WHERE hour_ms>=?", (start,)).fetchall()
            bf = c.execute("SELECT * FROM net_usage_backfill WHERE to_ms>?", (start,)).fetchall()
            apps = c.execute("SELECT name, SUM(rx) rx, SUM(tx) tx FROM net_app_daily WHERE day>=? GROUP BY name ORDER BY SUM(rx)+SUM(tx) DESC LIMIT 12",
                             (local_day(start),)).fetchall()
        finally: c.close()
        laptop = [0, 0]; containers = [0, 0]
        for r in rows:
            if is_physical(r["iface"]): laptop[0] += r["rx"]; laptop[1] += r["tx"]
            elif is_container_bridge(r["iface"]): containers[0] += r["tx"]; containers[1] += r["rx"]   # bridge tx = into containers
        before = [0, 0]; before_from = None
        for r in bf:
            span = max(1, r["to_ms"] - r["from_ms"])
            frac = 1.0 if r["from_ms"] >= start else max(0.0, (r["to_ms"] - start) / span)
            if is_container_bridge(r["iface"]):
                containers[0] += int(r["tx"] * frac); containers[1] += int(r["rx"] * frac); continue
            if not is_physical(r["iface"]): continue
            before[0] += int(r["rx"] * frac); before[1] += int(r["tx"] * frac)
            before_from = max(start, r["from_ms"]) if before_from is None else min(before_from, max(start, r["from_ms"]))
        used = laptop[0] + laptop[1] + before[0] + before[1]
        days: dict[str, int] = {}
        for r in daily:
            if is_physical(r["iface"]):
                k = local_day(r["hour_ms"]); days[k] = days.get(k, 0) + r["rx"] + r["tx"]
        # rate over the span actually measured (the laptop may have been off / rebooted early in the cycle)
        c2 = self.conn_factory()
        try: first = c2.execute("SELECT MIN(hour_ms) FROM net_usage_hourly WHERE hour_ms>=?", (start,)).fetchone()[0]
        finally: c2.close()
        measured_from = min(x for x in (before_from, first, ms) if x is not None)
        elapsed = max(ms - measured_from, 3_600_000); length = end - start
        return {"start_ms": start, "end_ms": end, "billing_day": bday, "cap_gb": cap, "alert_gb": alert, "cap_enabled": cap > 0 or alert > 0,
                "used_bytes": used, "used_gb": round(used / GB, 2),
                "laptop": {"rx": laptop[0] + before[0], "tx": laptop[1] + before[1]},
                "before_tracking": {"bytes": before[0] + before[1], "from_ms": before_from} if before[0] + before[1] else None,
                "containers": {"rx": containers[0], "tx": containers[1]},
                "measured_from_ms": measured_from,
                "projected_gb": round(used / elapsed * length / GB, 1),
                "per_day_gb": round(used / elapsed * 86_400_000 / GB, 1),
                "days": [{"day": k, "bytes": v} for k, v in sorted(days.items())],
                "apps": [{"name": r["name"], "rx": r["rx"], "tx": r["tx"]} for r in apps],
                "scope": "laptop",
                "note": "Measured on this laptop only (all its traffic since tracking began, plus its traffic since boot before that). "
                        "Other devices' usage is counted only by the router."}

    def check_cap(self, now: float):
        """Laptop-side alert (dashboard + desktop notification) once per cycle at the alert level and at the cap."""
        if self.alerts is None or self.s is None: return
        if not (getattr(self.s, "data_cap_gb", 0) or getattr(self.s, "data_alert_gb", 0)): return     # optional feature, off by default
        cy = self.cycle(now)
        for level, key, sev in ((cy["alert_gb"], "alert", "warning"), (cy["cap_gb"], "cap", "critical")):
            if level <= 0 or cy["used_gb"] < level: continue
            title = (f"Data usage {cy['used_gb']:,.0f} GB of {cy['cap_gb']:,.0f} GB this billing cycle"
                     + (" (cap reached)" if key == "cap" else f" (alert at {cy['alert_gb']:,.0f} GB)"))
            lock = getattr(self.alerts, "_lock", None) or threading.Lock()
            with lock:
                created = self.alerts._create("data_cap", sev, title, {"cycle_start": cy["start_ms"], "used_gb": cy["used_gb"], "scope": cy["scope"]},
                                              f"data_cap:{key}:{cy['start_ms']}")
            if created and not getattr(self.s, "desktop_notifications", False):
                self.notify(title, sev)

    # ------------------------------------------------------------------ per-app TCP usage
    def sample_apps(self, now: float):
        if not self.plat.capabilities()["per_app_traffic"]: return
        cur = self.plat.tcp_connections(self.run)
        mono = time.monotonic()
        prev, dt = self._ss_prev, (mono - self._ss_t) if self._ss_t else None
        self._ss_prev, self._ss_t = cur, mono
        if prev is None or not dt: return      # first sample is the baseline
        agg: dict[str, list[float]] = {}
        for k, (name, rx, tx) in cur.items():
            p = prev.get(k)
            drx, dtx = (rx - p[1], tx - p[2]) if p else (rx, tx)
            if drx < 0 or dtx < 0: drx, dtx = rx, tx
            if not drx and not dtx: continue
            a = agg.setdefault(name, [0, 0]); a[0] += drx; a[1] += dtx
        day = local_day(int(now * 1000))
        with self.lock:
            for name, (rx, tx) in agg.items():
                x = self._apps_pending.setdefault((day, name), [0, 0]); x[0] += int(rx); x[1] += int(tx)
            self.apps_now = sorted(({"name": n, "rx_bps": rx / dt, "tx_bps": tx / dt} for n, (rx, tx) in agg.items()),
                                   key=lambda x: -(x["rx_bps"] + x["tx_bps"]))[:10]

    def _flush_apps(self):
        with self.lock:
            pending, self._apps_pending = self._apps_pending, {}
        if not pending: return
        c = self.conn_factory()
        try:
            c.executemany("INSERT INTO net_app_daily VALUES(?,?,?,?) ON CONFLICT(day, name) DO UPDATE SET rx=rx+excluded.rx, tx=tx+excluded.tx",
                          [(day, n, v[0], v[1]) for (day, n), v in pending.items()])
        finally: c.close()

    def apps(self, now: float, days: int = 1, n: int = 10) -> list[dict]:
        self._flush_apps()
        first = local_day(local_midnight_ms(now, days - 1))
        c = self.conn_factory()
        try:
            rows = c.execute("SELECT name, SUM(rx) rx, SUM(tx) tx FROM net_app_daily WHERE day>=? GROUP BY name ORDER BY SUM(rx)+SUM(tx) DESC LIMIT ?",
                             (first, n)).fetchall()
        finally: c.close()
        with self.lock: live = {a["name"]: a for a in self.apps_now}
        return [{"name": r["name"], "rx": r["rx"], "tx": r["tx"],
                 "rx_bps": (live.get(r["name"]) or {}).get("rx_bps"), "tx_bps": (live.get(r["name"]) or {}).get("tx_bps")} for r in rows]

    # ------------------------------------------------------------------ LAN devices
    def scan_lan(self, now: float):
        t0 = time.perf_counter()
        dev, ip, gw = self.lan_iface()
        if not dev or not ip:
            self.scan.update(at=int(now * 1000), error="not connected to a network", online=[]); return
        mask = next((a.netmask for a in psutil.net_if_addrs().get(dev, []) if a.family == socket.AF_INET), "255.255.255.0")
        net = ipaddress.ip_network(f"{ip}/{mask}", strict=False)
        if net.prefixlen < 22: net = ipaddress.ip_network(f"{ip}/24", strict=False)   # don't sweep huge networks
        if self.sweep_enabled:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                for h in net.hosts():
                    if str(h) == ip: continue
                    try: s.sendto(b"", (str(h), 9))
                    except OSError: pass
            finally: s.close()
            self._stop.wait(9)       # unanswered entries go DELAY -> PROBE -> FAILED within ~8 s
        found = self.plat.lan_neighbours(dev, self.run)
        own_mac = next((a.address.lower() for a in psutil.net_if_addrs().get(dev, []) if a.family == psutil.AF_LINK), None)
        if own_mac: own_mac = own_mac.replace("-", ":"); found.append((ip, own_mac))   # psutil gives AA-BB-.. on Windows
        ms = int(now * 1000)
        c = self.conn_factory()
        try:
            known = {r["mac"]: dict(r) for r in c.execute("SELECT * FROM lan_devices")}
            for addr, mac in found:
                k = known.get(mac)
                hostname = (k or {}).get("hostname")
                checked = (k or {}).get("name_checked_at") or 0
                if mac == own_mac: hostname = socket.gethostname(); checked = ms
                elif not hostname and ms - checked > 3600_000 and self.mdns:
                    hostname = self.mdns(addr); checked = ms
                vendor = (k or {}).get("vendor") or vendor_for(mac)
                c.execute("""INSERT INTO lan_devices(mac, ip, hostname, vendor, first_seen, last_seen, scans_seen, name_checked_at)
                             VALUES(?,?,?,?,?,?,1,?) ON CONFLICT(mac) DO UPDATE SET ip=excluded.ip, hostname=excluded.hostname,
                             vendor=excluded.vendor, last_seen=excluded.last_seen, scans_seen=scans_seen+1, name_checked_at=excluded.name_checked_at""",
                          (mac, addr, hostname, vendor, ms, ms, checked))
        finally: c.close()
        self.scan.update(at=ms, ms=int((time.perf_counter() - t0) * 1000), subnet=str(net), online=[m for _, m in found],
                         error=None, gateway=gw, own_mac=own_mac)

    def devices(self, now: float) -> dict:
        c = self.conn_factory()
        try: rows = [dict(r) for r in c.execute("SELECT * FROM lan_devices ORDER BY last_seen DESC, first_seen")]
        finally: c.close()
        at = self.scan.get("at")
        # a sleeping phone can miss one sweep: online = seen in this scan or the previous one
        grace = (at - (self.SCAN_EVERY + 60) * 1000) if at else None
        gw = self.scan.get("gateway"); own = self.scan.get("own_mac")
        out = []
        for r in rows:
            online = bool(grace is not None and r["last_seen"] >= grace)
            out.append({"mac": r["mac"], "ip": r["ip"], "hostname": r["hostname"], "vendor": r["vendor"],
                        "private_mac": private_mac(r["mac"]), "online": online, "first_seen": r["first_seen"], "last_seen": r["last_seen"],
                        "is_gateway": r["ip"] == gw and online, "is_self": r["mac"] == own})
        out.sort(key=lambda d: (not d["online"], not d["is_self"], not d["is_gateway"], -d["last_seen"], d["ip"] or ""))
        return {"scanned_at": at, "scan_ms": self.scan.get("ms"), "subnet": self.scan.get("subnet"), "error": self.scan.get("error"),
                "online": sum(1 for d in out if d["online"]), "total": len(out), "list": out[:100]}

    # ------------------------------------------------------------------ maintenance + read API
    def maintenance(self, now: float):
        ms = int(now * 1000)
        c = self.conn_factory()
        try:
            c.execute("DELETE FROM net_quality WHERE ts_ms<?", (ms - 7 * 86_400_000,))
            c.execute("DELETE FROM net_usage_hourly WHERE hour_ms<?", (ms - 400 * 86_400_000,))
            c.execute("DELETE FROM net_app_daily WHERE day<?", (local_day(ms - 90 * 86_400_000),))
            c.execute("DELETE FROM lan_devices WHERE last_seen<?", (ms - 180 * 86_400_000,))
        finally: c.close()

    def quality_summary(self) -> dict:
        with self.lock: q = list(self.quality)
        last = q[-1] if q else {}
        recent = [x for x in q if x["inet_loss"] is not None][-20:]   # last ~10 min
        avg_loss = round(sum(x["inet_loss"] for x in recent) / len(recent), 1) if recent else None
        return {"gateway_ms": last.get("gw_ms"), "gateway_loss": last.get("gw_loss"), "internet_ms": last.get("inet_ms"),
                "internet_loss": last.get("inet_loss"), "internet_loss_10m": avg_loss, "target": INET_TARGET, "checked_at": last.get("t"),
                "series": [{"t": x["t"], "gw": x["gw_ms"], "inet": x["inet_ms"], "loss": x["inet_loss"], "signal": x["signal_dbm"]} for x in q]}

    def snapshot(self, now: float | None = None, days: int = 1) -> dict:
        now = now or time.time()
        days = 7 if days == 7 else 30 if days == 30 else 1
        with self.lock: wifi = dict(self.wifi)
        live = []
        if self.sysmon is not None:
            live = [{"t": p["t"], "rx": p.get("net_rx"), "tx": p.get("net_tx")} for p in self.sysmon.ring_series(300)[::5]]
        L = (self.sysmon.snapshot().get("latest") or {}) if self.sysmon is not None else {}
        net = L.get("net") or {}
        return {"server_time": int(now * 1000), "wifi": wifi, "quality": self.quality_summary(),
                "live": {"rx_bps": net.get("rx_bps"), "tx_bps": net.get("tx_bps"), "series": live},
                "usage": self.usage(now), "cycle": self.cycle(now), "apps": {"days": days, "list": self.apps(now, days)},
                "devices": self.devices(now),
                "notes": ["Per-device data usage for other devices is counted only by the router; this laptop can see who is "
                          "connected, not how much each one downloads.",
                          "Laptop app usage counts TCP connections only (UDP / QUIC video calls and some browser traffic are not included)."]}

    def brief(self, now: float | None = None) -> dict:
        """Small summary for /api/mobile (alerts in the phone's background service)."""
        now = now or time.time()
        with self.lock: wifi = dict(self.wifi)
        q = self.quality_summary()
        d = self.devices(now)
        cy = self.cycle(now)
        return {"cycle": {k: cy[k] for k in ("start_ms", "end_ms", "cap_gb", "alert_gb", "used_gb", "projected_gb", "scope")},
                "ssid": wifi.get("ssid"), "signal_dbm": wifi.get("signal_dbm"), "connected": wifi.get("connected"),
                "gateway_loss": q["gateway_loss"], "internet_loss": q["internet_loss"], "internet_ms": q["internet_ms"],
                "checked_at": q["checked_at"], "online": d["online"], "scanned_at": d["scanned_at"],
                "devices": [{"mac": x["mac"], "ip": x["ip"], "name": x["hostname"] or x["vendor"], "first_seen": x["first_seen"],
                             "private_mac": x["private_mac"]} for x in sorted(d["list"], key=lambda x: -x["first_seen"])[:10]]}
