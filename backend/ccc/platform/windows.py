"""Windows platform: psutil for cpu/memory/disk/process/battery/net counters, plus small parsers for the built-in tools
(`netsh wlan`, `route print`, `ping`, `arp -a`), WMI temperatures when the firmware exposes them, PowerShell toasts and an
HKCU Run-key autostart entry. No admin rights needed anywhere. Everything is argument lists (no shell=True), with
timeouts and CREATE_NO_WINDOW (base.run_cmd).

TESTED ONLY WITH FAKES on Linux (parsers run against synthetic samples); real runs happen on the CI windows runner.
Parsers read the English output of these tools; on a localised Windows they find nothing and report 'not connected' /
no data rather than guessing.
"""
from __future__ import annotations
import ipaddress, json, logging, os, re, shutil, socket, subprocess, sys, time

import psutil

from .base import Platform, Runner, run_cmd, run_rc, popen_flags, UNAVAILABLE

log = logging.getLogger("ccc.platform.windows")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Laptop Monitor"
RUN_MAX = 260                      # Explorer ignores Run entries of 260+ characters
WIFI_NAME = re.compile(r"wi-?fi|wlan|wireless", re.I)
NO_DATA = "no temperature sensor exposed by this PC's firmware (Windows reports none without vendor drivers)"
POWERSHELL_TOAST_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
TOAST_SCRIPT = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
    "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
    "$t = [System.Security.SecurityElement]::Escape($env:LM_TITLE);"
    "$b = [System.Security.SecurityElement]::Escape($env:LM_BODY);"
    "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
    "$x.LoadXml(\"<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>\");"
    "$n = New-Object Windows.UI.Notifications.ToastNotification $x;"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:LM_APPID).Show($n)")
TEMP_SCRIPT = ("Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature | "
               "Select-Object InstanceName, CurrentTemperature | ConvertTo-Json -Compress")


# ------------------------------------------------------------------------------------------------ parsers
def _kv(text: str) -> dict[str, str]:
    """'  Key        : value' lines -> {key: value}; the first occurrence wins (netsh repeats BSSID blocks)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z0-9 ()/_-]*?)\s*:\s*(.*?)\s*$", line)
        if m and m.group(1) not in out: out[m.group(1)] = m.group(2)
    return out


_STANDARD = {"802.11be": "Wi-Fi 7", "802.11ax": "Wi-Fi 6", "802.11ac": "Wi-Fi 5", "802.11n": "Wi-Fi 4"}


def parse_netsh_wlan(text: str) -> dict:
    """First wireless interface of `netsh wlan show interfaces` (English labels)."""
    kv = _kv(text or "")
    if not kv.get("State") and not kv.get("SSID"):
        if re.search(r"location permission", text or "", re.I):     # Windows 11 24H2+: WLAN details need Location access
            return {"connected": False, "note": "Windows hides Wi-Fi details until Location access is allowed (Settings > Privacy > Location)"}
        return {"connected": False}
    if kv.get("State", "").lower() != "connected": return {"connected": False}
    num = lambda s: float(m.group(0)) if s and (m := re.search(r"\d+(\.\d+)?", s)) else None
    sig = num(kv.get("Signal"))
    ch = num(kv.get("Channel"))
    ch = int(ch) if ch is not None else None
    radio = kv.get("Radio type")
    band = kv.get("Band") or (None if ch is None else "2.4 GHz" if ch <= 14 else "5 GHz" if 32 <= ch <= 177 else None)
    return {"connected": True, "ssid": kv.get("SSID") or None, "bssid": (kv.get("BSSID") or kv.get("AP BSSID") or "").lower().replace("-", ":") or None,
            "quality_pct": None if sig is None else max(0, min(100, int(sig))), "signal_dbm": None,   # Windows reports % only
            "channel": ch, "band": band, "freq_mhz": None, "radio_type": radio, "standard": _STANDARD.get((radio or "").lower()),
            "width_mhz": None, "rx_mbps": num(kv.get("Receive rate (Mbps)")), "tx_mbps": num(kv.get("Transmit rate (Mbps)"))}


def parse_route_print(text: str) -> tuple[str | None, str | None]:
    """(interface IPv4, gateway) of the lowest-metric 0.0.0.0/0 route in `route print -4` output."""
    best = None
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 5 and p[0] == "0.0.0.0" and p[1] == "0.0.0.0" and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", p[2]) and p[4].isdigit():
            if best is None or int(p[4]) < best[0]: best = (int(p[4]), p[3], p[2])
    return (best[1], best[2]) if best else (None, None)


def parse_ping_windows(text: str) -> tuple[float | None, float | None]:
    """(rtt ms, loss %) from English `ping -n N` output; (None, None) when ping did not run."""
    m = re.search(r"Sent = (\d+), Received = (\d+), Lost = (\d+)", text)
    if not m: return None, None
    sent, got = int(m.group(1)), int(m.group(2))
    # 'Reply from <gateway>: Destination host unreachable.' counts as Received on Windows but is not an answer from the target
    bad = len(re.findall(r"unreachable|TTL expired|General failure", text, re.I))
    got = max(0, got - bad)
    loss = 100.0 * (sent - got) / sent if sent else None
    r = re.search(r"Average = (\d+)ms", text) or re.search(r"time[=<](\d+)ms", text)
    return (float(r.group(1)) if r and got else None), loss


def parse_arp_a(text: str, own_ip: str | None = None) -> list[tuple[str, str]]:
    """[(ip, mac)] of dynamic entries from `arp -a`; only the section for own_ip when given (and found)."""
    sections: list[tuple[str, list[tuple[str, str]]]] = []
    for line in text.splitlines():
        m = re.match(r"^\s*Interface:\s*(\d+\.\d+\.\d+\.\d+)", line)
        if m: sections.append((m.group(1), [])); continue
        e = re.match(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\s+(\w+)", line)
        if e and sections and e.group(3).lower() == "dynamic":
            sections[-1][1].append((e.group(1), e.group(2).lower().replace("-", ":")))
    if own_ip and any(ip == own_ip for ip, _ in sections):
        sections = [x for x in sections if x[0] == own_ip]
    return [pair for _, entries in sections for pair in entries]


def parse_temperatures(text: str) -> list[dict]:
    """MSAcpi_ThermalZoneTemperature JSON (object or list; tenths of Kelvin) -> temperature records. Implausible values are dropped."""
    try: d = json.loads(text)
    except (ValueError, TypeError): return []
    out = []
    for e in (d if isinstance(d, list) else [d]):
        try: c = float(e["CurrentTemperature"]) / 10.0 - 273.15
        except (KeyError, TypeError, ValueError): continue
        if not 0 < c < 150: continue
        name = str(e.get("InstanceName") or "ACPI thermal zone")
        out.append({"chip": "acpi", "label": name.split("\\")[-1] or name, "current": round(c, 1), "high": None, "critical": None})
    return out


class WinReg:
    """HKCU Run-key access through the standard library (imported lazily: winreg exists only on Windows)."""
    def get(self, name: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k: return winreg.QueryValueEx(k, name)[0]
        except FileNotFoundError: return None

    def set(self, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> bool:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k: winreg.DeleteValue(k, name)
            return True
        except FileNotFoundError: return False


def pythonw_for(python: str) -> str:
    """Windowless interpreter next to python.exe, if there is one."""
    d, base = os.path.split(python)
    if base.lower() == "python.exe":
        cand = os.path.join(d, "pythonw.exe")
        if os.path.exists(cand): return cand
    return python


# ------------------------------------------------------------------------------------------------ platform
class WindowsPlatform(Platform):
    name = "windows"
    SUPPORTED = frozenset({"cpu", "memory", "disks", "processes", "network_usage", "battery", "wifi_link", "lan_neighbours",
                           "notifications", "service"})
    TEMP_CACHE_S = 30
    TEMP_RETRY_S = 300

    def __init__(self, root: str = "/", nvidia_smi=None, run: Runner | None = None, rc_run=None, reg=None, spawn=None):
        self._run = run or run_cmd            # injectable for tests
        self._rc = rc_run or run_rc
        self._reg = reg or WinReg()
        self._spawn = spawn or subprocess.Popen
        self._temp_cache: tuple[float, list[dict]] | None = None
        self._temps_seen = False
        self._temp_fail_at = 0.0

    def capabilities(self) -> dict[str, bool]:
        c = super().capabilities()
        c["temperatures"] = self._temps_seen
        return c

    def pressure(self) -> dict: return {}

    # ---- temperatures: only what the firmware really reports; never invented
    def temperatures(self) -> list[dict]:
        now = time.monotonic()
        if self._temp_cache and now - self._temp_cache[0] < self.TEMP_CACHE_S: return self._temp_cache[1]
        if self._temp_fail_at and now - self._temp_fail_at < self.TEMP_RETRY_S: return []
        ps = shutil.which("powershell") or shutil.which("pwsh")
        out = self._run([ps, "-NoProfile", "-NonInteractive", "-Command", TEMP_SCRIPT], 5) if ps else ""
        temps = parse_temperatures(out)
        if temps: self._temp_cache, self._temps_seen = (now, temps), True
        else: self._temp_fail_at, self._temps_seen = now, False   # typical: needs admin or the BIOS exposes no zone
        return temps

    # ---- network
    def wifi_iface(self) -> str | None:
        try: stats = psutil.net_if_stats()
        except Exception: return None
        names = [n for n in stats if WIFI_NAME.search(n)]
        names.sort(key=lambda n: not stats[n].isup)
        return names[0] if names else None

    def wifi_link(self, iface, run: Runner = run_cmd) -> dict:
        text = run(["netsh", "wlan", "show", "interfaces"], 5)
        if not text.strip(): return {"connected": False}
        return parse_netsh_wlan(text)

    def default_route(self, run: Runner = run_cmd):
        ip, gw = parse_route_print(run(["route", "print", "-4", "0.0.0.0"], 5))
        if not ip: return None, None
        try:
            for name, addrs in psutil.net_if_addrs().items():
                if any(a.family == socket.AF_INET and a.address == ip for a in addrs): return name, gw
        except Exception: pass
        return None, gw

    def ping(self, host, run: Runner = run_cmd):
        return parse_ping_windows(run(["ping", "-n", "1", "-w", "1000", host], 4))

    def tcp_connections(self, run: Runner = run_cmd) -> dict:
        """Established non-loopback TCP sockets via psutil. Windows has no per-socket byte counters, so the byte
        values are 0 and 'per_app_traffic' stays off. Without admin rights some pids are unknown (-> pid 0)."""
        try: conns = psutil.net_connections(kind="tcp")
        except (psutil.AccessDenied, OSError): return {}
        names: dict[int, str] = {}
        out = {}
        for c in conns:
            if c.status != psutil.CONN_ESTABLISHED or not c.raddr or not c.laddr: continue
            try:
                if ipaddress.ip_address(c.raddr.ip.split("%")[0]).is_loopback: continue
            except ValueError: continue
            pid = c.pid or 0
            if pid and pid not in names:
                try: names[pid] = psutil.Process(pid).name()
                except (psutil.Error, OSError): names[pid] = "pid %d" % pid
            out[(f"{c.laddr.ip}:{c.laddr.port}", f"{c.raddr.ip}:{c.raddr.port}", pid)] = (names.get(pid, "other users"), 0, 0)
        return out

    def lan_neighbours(self, iface, run: Runner = run_cmd):
        own = None
        try: own = next((a.address for a in psutil.net_if_addrs().get(iface, []) if a.family == socket.AF_INET), None)
        except Exception: pass
        return parse_arp_a(run(["arp", "-a"], 5), own)

    # ---- notifications (built-in Windows.UI.Notifications through PowerShell; text goes via environment, never into code)
    def notify(self, title, body="", severity="normal", icon=None) -> bool:
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            log.info("notification (no PowerShell): %s %s", title, body); return False
        env = {**os.environ, "LM_TITLE": title, "LM_BODY": body, "LM_APPID": POWERSHELL_TOAST_APP_ID}
        try:
            subprocess.Popen([ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", TOAST_SCRIPT], env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_flags())
            return True
        except OSError:
            log.info("notification failed to launch: %s", title); return False

    # ---- autostart at logon: a value under HKCU\...\CurrentVersion\Run (per user, never needs admin; schtasks /SC ONLOGON
    #      does: a logon trigger without /RU is "any user" and a standard account gets "Access is denied").
    def service_name(self) -> str: return RUN_VALUE

    def _running(self) -> list:
        """Our server processes (`... -m ccc.cli serve`), excluding this process."""
        found = []
        try:
            for p in psutil.process_iter(["pid", "cmdline"]):
                c = p.info.get("cmdline") or []
                if p.info["pid"] != os.getpid() and "ccc.cli" in c and "serve" in c: found.append(p)
        except Exception: pass
        return found

    def _running_by_process(self) -> bool: return bool(self._running())

    def _importable(self, python: str) -> bool:
        """The Run entry starts in an arbitrary folder with no PYTHONPATH: ccc must import from there (the installer writes a .pth)."""
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        try:
            return subprocess.run([python, "-c", "import ccc.cli"], cwd=os.path.expanduser("~"), env=env, capture_output=True,
                                  timeout=30, stdin=subprocess.DEVNULL, **popen_flags()).returncode == 0
        except (OSError, subprocess.SubprocessError): return False

    def service_status(self) -> dict:
        try: cmd = self._reg.get(RUN_VALUE)
        except OSError as e: return {"supported": False, "installed": False, "active": False, "detail": f"registry not available: {e}"}
        active = self._running_by_process()
        return {"supported": True, "installed": bool(cmd), "active": active,
                "detail": "running" if active else "starts at logon" if cmd else "not installed"}

    def service_install(self, settings, python, enable=True) -> dict:
        exe = pythonw_for(python)
        cmd = subprocess.list2cmdline([exe, "-m", "ccc.cli", "serve"])
        if len(cmd) >= RUN_MAX: return {"ok": False, "detail": f"command line too long for the Run key ({len(cmd)} >= {RUN_MAX} chars)"}
        if not self._importable(exe):
            return {"ok": False, "detail": f"{exe} cannot import ccc outside the app folder; install with install\\install.ps1 (it sets the import path)"}
        try:
            if enable: self._reg.set(RUN_VALUE, cmd)
            else: self._reg.delete(RUN_VALUE)
        except OSError as e: return {"ok": False, "detail": f"cannot write HKCU\\{RUN_KEY}: {e}"}
        return {"ok": True, "detail": f"starts at logon (HKCU\\{RUN_KEY} -> {RUN_VALUE}): {cmd}"}

    def service_uninstall(self) -> dict:
        try: had = self._reg.delete(RUN_VALUE)
        except OSError as e: return {"ok": False, "detail": f"cannot edit HKCU\\{RUN_KEY}: {e}"}
        return {"ok": True, "detail": "removed" if had else "not installed"}

    def _stop_all(self, wait: float = 8.0) -> bool:
        procs = self._running()
        for p in procs:
            try: p.terminate()
            except psutil.Error: pass
        try: _, alive = psutil.wait_procs(procs, timeout=wait)
        except Exception: alive = []
        for p in alive:
            try: p.kill()
            except psutil.Error: pass
        return True

    def _launch(self) -> dict:
        try: cmd = self._reg.get(RUN_VALUE)
        except OSError: cmd = None
        m = re.match(r'^"([^"]+)"', cmd or "")
        if not m: return {"ok": False, "detail": "not installed"}
        flags = 0x00000008 | 0x00000200 | 0x08000000           # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        try:
            self._spawn([m.group(1), "-m", "ccc.cli", "serve"], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
        except OSError as e: return {"ok": False, "detail": f"could not start {m.group(1)}: {e}"}
        return {"ok": True, "detail": "started"}

    def service_control(self, action: str) -> dict:
        if action not in ("start", "stop", "restart"): return {"ok": False, "detail": UNAVAILABLE}
        if action in ("stop", "restart"):
            self._stop_all()
            if action == "stop": return {"ok": True, "detail": "stopped"}
        elif self._running_by_process():
            return {"ok": True, "detail": "already running"}
        return self._launch()
