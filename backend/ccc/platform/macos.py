"""macOS platform: psutil basics, `pmset` battery, `system_profiler` / `ipconfig` Wi-Fi, `route`/`ping`/`arp`/`lsof`,
osascript notifications and a LaunchAgent. No sudo anywhere.

TESTED ONLY WITH FAKES on Linux (parsers run against synthetic samples); real runs happen on the CI macos runner.
Temperatures need root (powermetrics / SMC) and are reported as unavailable, never guessed.
macOS 14.4+ hides the Wi-Fi network name (<redacted>) from processes without Location permission; then the SSID is None.
"""
from __future__ import annotations
import ipaddress, json, logging, os, plistlib, re, shutil, subprocess, time
from pathlib import Path

import psutil

from .base import Platform, Runner, run_cmd, run_rc, popen_flags, UNAVAILABLE
from .linux import parse_ping

log = logging.getLogger("ccc.platform.macos")
LABEL = "io.github.tushar0905.laptopmonitor"
TEMP_NOTE = "macOS exposes CPU temperature only to root (powermetrics/SMC); not collected"
NOTIFY_SCRIPT = ["on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run"]


# ------------------------------------------------------------------------------------------------ parsers
def parse_pmset_batt(text: str) -> dict | None:
    """`pmset -g batt` -> {percent, ac_online, status, seconds_remaining}; None when there is no internal battery."""
    m = re.search(r"-InternalBattery[^\t\n]*\s+(\d+)%;\s*([^;\n]+?)(?:;\s*([^;\n]*?))?\s*(?:present:.*)?$", text, re.M)
    if not m: return None
    pct, state, rest = int(m.group(1)), m.group(2).strip().lower(), (m.group(3) or "").strip()
    ac = "'ac power'" in text.lower()
    status = {"charging": "Charging", "discharging": "Discharging", "charged": "Full", "finishing charge": "Charging",
              "ac attached": "Not charging"}.get(state, state.capitalize())
    secs = None
    t = re.match(r"(\d+):(\d+) remaining", rest)
    if t and state in ("charging", "discharging", "finishing charge"): secs = int(t.group(1)) * 3600 + int(t.group(2)) * 60
    return {"present": True, "percent": float(pct), "ac_online": ac, "status": status, "seconds_remaining": secs}


def parse_route_get(text: str) -> tuple[str | None, str | None]:
    """(interface, gateway) from `route -n get default`."""
    gw = re.search(r"^\s*gateway:\s*(\S+)", text, re.M); dev = re.search(r"^\s*interface:\s*(\S+)", text, re.M)
    return (dev.group(1) if dev else None, gw.group(1) if gw else None)


def parse_arp_an(text: str, iface: str | None = None) -> list[tuple[str, str]]:
    """[(ip, mac)] from `arp -an` (macOS prints MAC octets without leading zeros: normalised here)."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^\S+ \((\d+\.\d+\.\d+\.\d+)\) at ([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5}) on (\S+)", line)
        if not m: continue                     # '(incomplete)' entries do not match
        ip, mac, dev = m.groups()
        if iface and dev != iface: continue
        mac = ":".join(o.zfill(2) for o in mac.lower().split(":"))
        if mac == "ff:ff:ff:ff:ff:ff": continue
        a = ipaddress.ip_address(ip)
        if a.is_multicast or ip.endswith(".255"): continue
        out.append((ip, mac))
    return out


def parse_lsof(text: str) -> dict:
    """{(local, peer, pid): (command, 0, 0)} for established non-loopback TCP sockets from `lsof -nP -iTCP -sTCP:ESTABLISHED`."""
    out = {}
    for line in text.splitlines()[1:]:
        m = re.match(r"^(\S+)\s+(\d+)\s+\S+\s+.*?\s(\S+?)->(\S+?)\s+\(ESTABLISHED\)", line)
        if not m: continue
        cmd, pid, local, peer = m.groups()
        host = peer.rsplit(":", 1)[0].strip("[]")
        try:
            if ipaddress.ip_address(host).is_loopback: continue
        except ValueError: continue
        out[(local, peer, int(pid))] = (cmd.replace("\\x20", " "), 0, 0)
    return out


def parse_airport_json(text: str, iface: str | None = None) -> dict:
    """Current Wi-Fi network from `system_profiler SPAirPortDataType -json`."""
    try: d = json.loads(text)
    except (ValueError, TypeError): return {"connected": False}
    for top in d.get("SPAirPortDataType", []):
        for it in top.get("spairport_airport_interfaces", []):
            if iface and it.get("_name") != iface: continue
            cur = it.get("spairport_current_network_information")
            if not cur: continue
            ssid = cur.get("_name")
            if ssid and ssid.startswith("<redacted"): ssid = None
            ch = re.match(r"(\d+)(?:\s*\(([\d.]+)\s*GHz(?:,\s*(\d+)\s*MHz)?)?", str(cur.get("spairport_network_channel") or ""))
            sig = re.match(r"(-?\d+)\s*dBm", str(cur.get("spairport_signal_noise") or ""))
            phy = str(cur.get("spairport_network_phymode") or "")
            dbm = int(sig.group(1)) if sig else None
            std = {"802.11be": "Wi-Fi 7", "802.11ax": "Wi-Fi 6", "802.11ac": "Wi-Fi 5", "802.11n": "Wi-Fi 4"}.get(phy.lower())
            rate = cur.get("spairport_network_rate")
            return {"connected": True, "ssid": ssid, "bssid": None, "channel": int(ch.group(1)) if ch and ch.group(1) else None,
                    "band": _BAND.get(ch.group(2), f"{ch.group(2)} GHz") if ch and ch.group(2) else None, "freq_mhz": None,
                    "width_mhz": int(ch.group(3)) if ch and ch.group(3) else None, "signal_dbm": dbm,
                    "quality_pct": None if dbm is None else max(0, min(100, 2 * (dbm + 100))),
                    "rx_mbps": float(rate) if isinstance(rate, (int, float)) else None, "tx_mbps": float(rate) if isinstance(rate, (int, float)) else None,
                    "standard": std, "radio_type": phy or None}
    return {"connected": False}


_BAND = {"2": "2.4 GHz", "2.4": "2.4 GHz"}     # system_profiler prints the 2.4 GHz band as "2GHz"


def parse_ipconfig_summary(text: str) -> dict:
    """Minimal fallback from `ipconfig getsummary en0`: connected + SSID only."""
    if not re.search(r"^\s*Active\s*:\s*TRUE", text, re.M | re.I) and not re.search(r"SSID\s*:", text): return {"connected": False}
    m = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", text, re.M)
    ssid = m.group(1) if m and not m.group(1).startswith("<redacted") else None
    return {"connected": bool(m), "ssid": ssid, "signal_dbm": None, "quality_pct": None}


def parse_wifi_device(text: str) -> str | None:
    """Device of the Wi-Fi hardware port from `networksetup -listallhardwareports`."""
    m = re.search(r"Hardware Port: (?:Wi-Fi|AirPort)\s*\nDevice: (\S+)", text)
    return m.group(1) if m else None


# ------------------------------------------------------------------------------------------------ platform
class MacPlatform(Platform):
    name = "macos"
    SUPPORTED = frozenset({"cpu", "memory", "disks", "processes", "network_usage", "battery", "wifi_link", "lan_neighbours",
                           "notifications", "service"})
    WIFI_CACHE_S = 60
    BOOTSTRAP_RETRY_S = 0.5

    def __init__(self, root: str = "/", nvidia_smi=None, home: Path | None = None, uid: int | None = None, rc_run=None):
        self._home = home
        self._uid = uid
        self._rc = rc_run or run_rc
        self._wifi_cache: tuple[float, dict] | None = None
        self._wifi_dev: str | None = None

    # ---- battery / temperatures
    def battery(self) -> dict | None:
        out = run_cmd(["pmset", "-g", "batt"], 5)
        b = parse_pmset_batt(out) if out else None
        return b if b is not None else super().battery()

    def temperatures(self) -> list[dict]:
        return []            # needs root; see TEMP_NOTE. Not faked.

    def thermal_extras(self) -> dict:
        return {"temperature_note": TEMP_NOTE}

    # ---- network
    def wifi_iface(self) -> str | None:
        if self._wifi_dev is None:
            self._wifi_dev = parse_wifi_device(run_cmd(["networksetup", "-listallhardwareports"], 5)) or "en0"
        return self._wifi_dev

    def wifi_link(self, iface, run: Runner = run_cmd) -> dict:
        now = time.monotonic()
        if self._wifi_cache and now - self._wifi_cache[0] < self.WIFI_CACHE_S: return dict(self._wifi_cache[1])   # system_profiler takes seconds
        info = parse_airport_json(run(["system_profiler", "SPAirPortDataType", "-json"], 25), iface)
        if not info.get("connected") and iface:
            info = parse_ipconfig_summary(run(["ipconfig", "getsummary", iface], 5))
        self._wifi_cache = (now, info)
        return dict(info)

    def default_route(self, run: Runner = run_cmd):
        return parse_route_get(run(["route", "-n", "get", "default"], 5))

    def ping(self, host, run: Runner = run_cmd):
        return parse_ping(run(["ping", "-c", "1", "-t", "1", host], 4))

    def tcp_connections(self, run: Runner = run_cmd) -> dict:
        """lsof (own processes without sudo); psutil needs root on macOS. No per-socket byte counters -> 'per_app_traffic' stays off."""
        out = parse_lsof(run(["lsof", "-nP", "-iTCP", "-sTCP:ESTABLISHED"], 8))
        if out: return out
        try: conns = psutil.net_connections(kind="tcp")
        except (psutil.AccessDenied, OSError): return {}
        res = {}
        for c in conns:
            if c.status != psutil.CONN_ESTABLISHED or not c.raddr or not c.laddr or c.raddr.ip in ("127.0.0.1", "::1"): continue
            res[(f"{c.laddr.ip}:{c.laddr.port}", f"{c.raddr.ip}:{c.raddr.port}", c.pid or 0)] = (f"pid {c.pid}" if c.pid else "other users", 0, 0)
        return res

    def lan_neighbours(self, iface, run: Runner = run_cmd):
        return parse_arp_an(run(["arp", "-an"], 5), iface)

    # ---- notifications: text is passed as argv to an `on run argv` script, never interpolated into AppleScript
    def notify(self, title, body="", severity="normal", icon=None) -> bool:
        exe = shutil.which("osascript")
        if not exe: return False
        argv = [exe]
        for l in NOTIFY_SCRIPT: argv += ["-e", l]
        safe = lambda t: (" " + t) if t.startswith("-") else t       # osascript would take a leading '-' as an option
        argv += [safe(title), safe(body) or " "]
        try:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_flags()); return True
        except OSError:
            return False

    # ---- LaunchAgent (per-user, no root)
    def service_name(self) -> str: return LABEL

    def _plist_path(self) -> Path:
        return (self._home or Path.home()) / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    def _domain(self) -> str: return f"gui/{self._uid if self._uid is not None else os.getuid()}"

    def _lc(self, *args: str, timeout: float = 15):
        return self._rc(["launchctl", *args], timeout)

    @staticmethod
    def plist_bytes(settings, python: str) -> bytes:
        d = {"Label": LABEL, "ProgramArguments": [python, "-m", "ccc.cli", "serve"], "WorkingDirectory": str(settings.root),
             "EnvironmentVariables": {"PYTHONPATH": str(Path(settings.root) / "backend"), "PYTHONUNBUFFERED": "1"},
             "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 5, "ProcessType": "Background", "Nice": 5,
             "StandardOutPath": "/dev/null", "StandardErrorPath": str(Path(settings.logs_dir) / "launchd.err.log")}
        return plistlib.dumps(d)

    def _bootstrap(self) -> tuple[int | None, str]:
        """launchctl bootstrap; retried briefly because right after a bootout it fails with 5 (Input/output error)."""
        rc, out = None, ""
        for i in range(4):
            rc, out = self._lc("bootstrap", self._domain(), str(self._plist_path()))
            if rc == 0 or self._loaded()[0]: return 0, out
            time.sleep(self.BOOTSTRAP_RETRY_S * (i + 1))
        return rc, out

    def _loaded(self) -> tuple[bool, str]:
        rc, out = self._lc("print", f"{self._domain()}/{LABEL}")
        return rc == 0, out

    def service_status(self) -> dict:
        if not shutil.which("launchctl") and self._rc is run_rc: return {"supported": False, "installed": False, "active": False, "detail": "launchctl not found"}
        installed = self._plist_path().exists()
        loaded, out = self._loaded()
        active = loaded and bool(re.search(r"state = running", out))
        return {"supported": True, "installed": installed, "active": active, "detail": "running" if active else "loaded" if loaded else "installed" if installed else "not installed"}

    def service_install(self, settings, python, enable=True) -> dict:
        p = self._plist_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True); Path(settings.logs_dir).mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.plist_bytes(settings, python))
        except OSError as e:
            return {"ok": False, "detail": f"cannot write {p}: {e.strerror}"}
        if enable:
            if self._loaded()[0]: self._lc("bootout", f"{self._domain()}/{LABEL}")    # re-run = upgrade: reload the new plist
            rc, out = self._bootstrap()
            if rc != 0: return {"ok": False, "detail": f"{p} written, but launchctl bootstrap failed: {out.strip()[:200]}"}
        return {"ok": True, "detail": str(p)}

    def service_uninstall(self) -> dict:
        if self._loaded()[0]: self._lc("bootout", f"{self._domain()}/{LABEL}")
        self._plist_path().unlink(missing_ok=True)
        return {"ok": True, "detail": "removed"}

    def service_control(self, action: str) -> dict:
        if action not in ("start", "stop", "restart") or not self._plist_path().exists(): return {"ok": False, "detail": UNAVAILABLE}
        target = f"{self._domain()}/{LABEL}"
        if action == "stop":
            if not self._loaded()[0]: return {"ok": True, "detail": "not running"}
            rc, out = self._lc("bootout", target); return {"ok": rc == 0, "detail": out.strip()}
        if not self._loaded()[0]:
            rc, out = self._bootstrap()
            return {"ok": rc == 0, "detail": out.strip()}       # RunAtLoad starts it
        rc, out = self._lc("kickstart", *(["-k"] if action == "restart" else []), target)
        return {"ok": rc == 0, "detail": out.strip()}
