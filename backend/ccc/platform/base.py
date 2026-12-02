"""Platform interface. One implementation per OS (linux.py, windows.py, macos.py), selected by sys.platform.

Everything the dashboard reads from the operating system goes through a `Platform`. Methods return None / empty values
(never invented numbers) when the OS cannot provide something; `capabilities()` says which features are real here and
`UNAVAILABLE` is the text shown for the rest.
"""
from __future__ import annotations
import os, platform as _stdlib_platform, shutil, socket, subprocess, sys, threading
from typing import Callable

import psutil

UNAVAILABLE = "not available on this OS"
Runner = Callable[..., str]


# ------------------------------------------------------------------------------------------ small shared helpers
def read_text(path, default=None):
    try:
        with open(path, "r") as f: return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return default


def to_int(v):
    try: return int(v)
    except (TypeError, ValueError): return None


def pct(a, b):
    return round(100.0 * a / b, 2) if b else None


def run_with_timeout(fn, timeout: float):
    """Run fn in a daemon thread; return (ok, value). A hung call (e.g. statvfs on a dying USB disk) is abandoned."""
    box = {}
    def target():
        try: box["v"] = fn()
        except Exception as e: box["e"] = e
    t = threading.Thread(target=target, daemon=True, name="ccc-guarded"); t.start(); t.join(timeout)
    if t.is_alive(): return False, TimeoutError("timed out")
    if "e" in box: return False, box["e"]
    return True, box.get("v")


def popen_flags() -> dict:
    """Extra subprocess kwargs: on Windows CREATE_NO_WINDOW so a service/background run never flashes a console."""
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def run_cmd(argv: list[str], timeout: float = 10.0) -> str:
    """stdout of a command (argument list, never a shell); '' if it is missing, fails to start or times out."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"}, stdin=subprocess.DEVNULL, **popen_flags())
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def run_rc(argv: list[str], timeout: float = 10.0) -> tuple[int | None, str]:
    """(returncode, stdout+stderr); (None, '') if the command is missing, fails to start or times out."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"}, stdin=subprocess.DEVNULL, **popen_flags())
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return None, ""


class Platform:
    """Base class. The defaults are the cross-platform psutil answers or 'unavailable'."""
    name = "generic"
    # feature -> True when this implementation really collects it (shown in the UI as "not available on this OS" otherwise)
    FEATURES = ("cpu", "memory", "disks", "processes", "network_usage", "battery", "temperatures", "gpu", "throttle",
                "pressure", "per_process_io", "wifi_link", "lan_neighbours", "per_app_traffic", "notifications", "service")
    SUPPORTED: frozenset = frozenset({"cpu", "memory", "disks", "processes", "network_usage"})

    def capabilities(self) -> dict[str, bool]:
        return {f: f in self.SUPPORTED for f in self.FEATURES}

    # ---- static facts
    def system_info(self) -> dict:
        freq = None
        try: freq = psutil.cpu_freq()
        except Exception: pass
        return {
            "manufacturer": None, "model": None, "model_version": None, "board": None, "bios": None,
            "os": f"{_stdlib_platform.system()} {_stdlib_platform.release()}".strip(), "kernel": _stdlib_platform.release(),
            "arch": _stdlib_platform.machine(), "hostname": socket.gethostname(), "cpu_model": _stdlib_platform.processor() or None,
            "cores_physical": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(logical=True),
            "cpu_max_mhz": round(freq.max) if freq and freq.max else None, "cpu_min_mhz": round(freq.min) if freq and freq.min else None,
            "ram_total": psutil.virtual_memory().total, "ram_config": None, "ram_config_note": UNAVAILABLE,
            "boot_time": int(psutil.boot_time() * 1000), "gpus": [],
        }

    # ---- slow-changing hardware readers
    def gpu(self) -> dict: return {"devices": [], "processes": [], "note": UNAVAILABLE}

    def battery(self) -> dict | None:
        try: b = psutil.sensors_battery()
        except Exception: b = None
        if b is None: return None
        return {"present": True, "percent": round(b.percent, 1), "ac_online": b.power_plugged,
                "status": "Charging" if b.power_plugged else "Discharging",
                "seconds_remaining": b.secsleft if isinstance(b.secsleft, int) and b.secsleft >= 0 else None}

    def throttle(self) -> dict | None: return None
    def thermal_extras(self) -> dict: return {}
    def block_devices(self) -> list[dict]: return []
    def pressure(self) -> dict: return {}

    def temperatures(self) -> list[dict]:
        """[{chip, label, current, high, critical}] from psutil where the OS exposes sensors."""
        fn = getattr(psutil, "sensors_temperatures", None)
        try: temps = fn() if fn else {}
        except Exception: temps = {}
        return [{"chip": chip, "label": e.label or chip, "current": e.current, "high": e.high, "critical": e.critical}
                for chip, entries in temps.items() for e in entries]

    # ---- processes
    def list_processes(self, now: float) -> list[dict]:
        """Raw process records: pid, ppid, name, uid, user, status, cpu_s (cumulative CPU seconds), rss, threads,
        start (epoch s), cmd (argv list or None), io (read_bytes, write_bytes) or None. Slower than the Linux /proc scan."""
        out = []
        attrs = ["pid", "ppid", "name", "username", "status", "cpu_times", "memory_info", "num_threads", "create_time", "cmdline"]
        for p in psutil.process_iter(attrs, ad_value=None):
            i = p.info
            ct, mi = i.get("cpu_times"), i.get("memory_info")
            out.append({"pid": i["pid"], "ppid": i.get("ppid") or 0, "name": i.get("name") or "?", "uid": None,
                        "user": i.get("username"), "status": i.get("status") or "?",
                        "cpu_s": (ct.user + ct.system) if ct else None, "rss": mi.rss if mi else 0,
                        "threads": i.get("num_threads") or 0, "start": i.get("create_time") or 0.0,
                        "cmd": i.get("cmdline") or None, "io": None})
        return out

    # ---- storage / network (portable parts use psutil in the callers; these are the OS-specific bits)
    def free_space(self, path) -> int:
        return shutil.disk_usage(path).free

    def wifi_iface(self) -> str | None: return None
    def wifi_link(self, iface: str | None, run: Runner = run_cmd) -> dict: return {"connected": False, "note": UNAVAILABLE}

    def default_route(self, run: Runner = run_cmd) -> tuple[str | None, str | None]:
        """(interface, gateway) of the default IPv4 route."""
        return None, None

    def ping(self, host: str, run: Runner = run_cmd) -> tuple[float | None, float | None]:
        """(average rtt ms, loss %) towards host; (None, None) when ping is unusable."""
        return None, None

    def tcp_connections(self, run: Runner = run_cmd) -> dict:
        """{(local, peer, pid): (process name, bytes received, bytes sent)} for established non-loopback TCP sockets."""
        return {}

    def lan_neighbours(self, iface: str, run: Runner = run_cmd) -> list[tuple[str, str]]:
        """[(ip, mac)] of reachable neighbours on iface."""
        return []

    # ---- desktop notifications
    def notify(self, title: str, body: str = "", severity: str = "normal", icon: str | None = None) -> bool:
        """Best-effort desktop notification (argument lists, no shell). True when something was launched."""
        return False

    # ---- service (autostart at login, no admin/root)
    def service_name(self) -> str: return "laptop-monitor"
    def service_status(self) -> dict: return {"supported": False, "installed": False, "active": False, "detail": UNAVAILABLE}
    def service_install(self, settings, python: str, enable: bool = True) -> dict: return {"ok": False, "detail": UNAVAILABLE}
    def service_uninstall(self) -> dict: return {"ok": False, "detail": UNAVAILABLE}
    def service_control(self, action: str) -> dict:
        """action: start | stop | restart"""
        return {"ok": False, "detail": UNAVAILABLE}
