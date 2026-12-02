"""Linux platform: the fast /proc and /sys readers, `ss`/`ip`/`iw` network collection, notify-send and a systemd
user unit. (Moved here from sysmon.py / netmon.py / cli.py; behaviour is unchanged.)"""
from __future__ import annotations
import html, ipaddress, json, logging, os, platform as _stdlib_platform, re, shutil, socket, subprocess, sys, time
from pathlib import Path

import psutil

from .base import Platform, Runner, read_text as _read, to_int as _int, pct as _pct, run_cmd, UNAVAILABLE

log = logging.getLogger("ccc.platform.linux")
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
BOOT = psutil.boot_time()
SBIN = os.pathsep.join(("/usr/sbin", "/sbin", "/usr/bin", "/bin"))
UNIT = "laptop-monitor.service"
_STATUS = {"R": "running", "S": "sleeping", "D": "disk-sleep", "Z": "zombie", "T": "stopped", "t": "tracing-stop",
           "I": "idle", "X": "dead", "P": "parked", "W": "waking", "K": "wakekill"}


def which(cmd: str) -> str | None:
    return shutil.which(cmd) or shutil.which(cmd, path=SBIN)


# ------------------------------------------------------------------------------------------------ parsers
_unit_re = re.compile(r"cgroup:\S*/([^/\s]+)\.(service|scope)\b")
_users: dict[int, str] = {}


def user_name(uid: int) -> str:
    if uid not in _users:
        try:
            import pwd
            _users[uid] = pwd.getpwuid(uid).pw_name
        except (KeyError, ImportError):
            _users[uid] = str(uid)
    return _users[uid]


def owner_label(line: str) -> str:
    """Name for a socket whose process can't be seen (another user's): its systemd unit and Linux user."""
    u = re.search(r"\buid:(\d+)", line)
    who = user_name(int(u.group(1))) if u else None
    m = _unit_re.search(line)
    unit = m.group(1) if m else None
    if unit and re.match(r"docker-[0-9a-f]{12,}", unit): unit = "Docker container"
    elif unit and unit.startswith("session-"): unit = None
    if unit and who: return f"{unit} ({who})"
    if unit: return unit
    return f"user {who}" if who else "other users"


def parse_iw_link(text: str) -> dict:
    if not text or "Not connected" in text: return {"connected": False}
    out: dict = {"connected": True}
    m = re.search(r"Connected to ([0-9a-f:]{17})", text); out["bssid"] = m.group(1) if m else None
    m = re.search(r"^\s*SSID: (.*)$", text, re.M); out["ssid"] = m.group(1).strip() if m else None
    m = re.search(r"freq: ([\d.]+)", text); f = float(m.group(1)) if m else None
    out["freq_mhz"] = f
    out["band"] = None if f is None else "2.4 GHz" if f < 3000 else "5 GHz" if f < 5925 else "6 GHz"
    out["channel"] = None if f is None else int((f - 2407) / 5) if f < 2484 else 14 if f < 3000 else int((f - 5000) / 5) if f < 5925 else int((f - 5950) / 5)
    m = re.search(r"signal: (-?\d+) dBm", text); out["signal_dbm"] = int(m.group(1)) if m else None
    out["quality_pct"] = None if out["signal_dbm"] is None else max(0, min(100, 2 * (out["signal_dbm"] + 100)))
    for k in ("rx", "tx"):
        m = re.search(rf"{k} bitrate: ([\d.]+) MBit/s(.*)", text)
        out[f"{k}_mbps"] = float(m.group(1)) if m else None
        if k == "rx" and m:
            rest = m.group(2)
            w = re.search(r"(\d+)MHz", rest); out["width_mhz"] = int(w.group(1)) if w else None
            out["standard"] = ("Wi-Fi 7" if "EHT" in rest else "Wi-Fi 6" if "HE-" in rest or " HE" in rest else
                               "Wi-Fi 5" if "VHT" in rest else "Wi-Fi 4" if "MCS" in rest else None)
    out.setdefault("width_mhz", None); out.setdefault("standard", None)
    return out


def parse_ping(text: str) -> tuple[float | None, float | None]:
    """(average rtt ms, loss %) from `ping -q` output; (None, None) if ping did not run."""
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", text)
    if not m: return None, None
    sent, got = int(m.group(1)), int(m.group(2))
    loss = 100.0 * (sent - got) / sent if sent else None
    r = re.search(r"= [\d.]+/([\d.]+)/", text)
    return (float(r.group(1)) if r and got else None), loss


_SS_USERS = re.compile(r'users:\(\("([^"]+)",pid=(\d+)')


def parse_ss(text: str) -> dict[tuple, tuple]:
    """{(local, peer, pid): (process name, bytes received, bytes sent+acked)} for established TCP sockets.
    Loopback connections are skipped: they are not network traffic."""
    out: dict[tuple, tuple] = {}
    cur = None
    for line in text.splitlines():
        if not line.strip(): continue
        if not line[0].isspace():
            parts = line.split()
            if len(parts) < 4: cur = None; continue
            local, peer = parts[2], parts[3]
            u = _SS_USERS.search(line)
            name, pid = (u.group(1), int(u.group(2))) if u else (owner_label(line), 0)
            host = peer.rsplit(":", 1)[0].strip("[]")
            if host.startswith("::ffff:"): host = host[7:]
            try: loop = ipaddress.ip_address(host.split("%")[0]).is_loopback
            except ValueError: loop = False
            cur = None if loop else (local, peer, pid, name)
        elif cur:
            rx = re.search(r"bytes_received:(\d+)", line); tx = re.search(r"bytes_acked:(\d+)", line)
            out[cur[:3]] = (cur[3], int(rx.group(1)) if rx else 0, int(tx.group(1)) if tx else 0)
            cur = None
    return out


def parse_neigh(text: str) -> list[tuple[str, str]]:
    """[(ip, mac)] for neighbours that answered (REACHABLE) in `ip -4 neigh show` output."""
    out = []
    for line in text.splitlines():
        m = re.match(r"(\d+\.\d+\.\d+\.\d+) .*lladdr ([0-9a-f:]{17}) .*\b(REACHABLE|PERMANENT)\b", line)
        if m: out.append((m.group(1), m.group(2)))
    return out




class LinuxPlatform(Platform):
    """Linux: /proc, /sys, `ss`, `ip`, `iw`, notify-send, systemd user units. `root` lets tests point /sys elsewhere."""
    name = "linux"
    SUPPORTED = frozenset(Platform.FEATURES)
    def __init__(self, root: str = "/", nvidia_smi: str | None = "nvidia-smi"):
        self.root = Path(root)
        self.nvidia_smi = shutil.which(nvidia_smi) if nvidia_smi else None
        self._gpu_names: dict[str, str] = {}
        self._nv_fail_until = 0.0

    def p(self, rel: str) -> Path:
        return self.root / rel.lstrip("/")

    # ---- system information
    def system_info(self) -> dict:
        dmi = {k: _read(self.p(f"/sys/class/dmi/id/{k}")) for k in
               ("sys_vendor", "product_name", "product_version", "board_vendor", "board_name", "bios_vendor", "bios_version", "bios_date")}
        osr = {}
        for line in (_read(self.p("/etc/os-release"), "") or "").splitlines():
            if "=" in line:
                k, v = line.split("=", 1); osr[k] = v.strip().strip('"')
        cpu_model = None
        for line in (_read(self.p("/proc/cpuinfo"), "") or "").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip(); break
        freq = None
        try: freq = psutil.cpu_freq()
        except Exception: pass
        vm = psutil.virtual_memory()
        return {
            "manufacturer": dmi["sys_vendor"], "model": dmi["product_name"], "model_version": dmi["product_version"],
            "board": " ".join(x for x in (dmi["board_vendor"], dmi["board_name"]) if x) or None,
            "bios": " ".join(x for x in (dmi["bios_vendor"], dmi["bios_version"], dmi["bios_date"]) if x) or None,
            "os": osr.get("PRETTY_NAME") or _stdlib_platform.system(), "kernel": _stdlib_platform.release(),
            "arch": _stdlib_platform.machine(), "hostname": socket.gethostname(),
            "cpu_model": cpu_model, "cores_physical": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(logical=True),
            "cpu_max_mhz": round(freq.max) if freq and freq.max else None, "cpu_min_mhz": round(freq.min) if freq and freq.min else None,
            "ram_total": vm.total,
            "ram_config": None, "ram_config_note": "Module/slot/speed details need root (dmidecode); not collected.",
            "boot_time": int(psutil.boot_time() * 1000),
            "gpus": [{"name": g["name"], "vendor": g["vendor"], "driver": g["driver"]} for g in self.pci_gpus()],
        }

    # ---- GPUs
    def pci_gpus(self) -> list[dict]:
        out = []
        base = self.p("/sys/bus/pci/devices")
        try: devs = sorted(base.iterdir())
        except OSError: return out
        vendors = {"0x10de": "nvidia", "0x8086": "intel", "0x1002": "amd"}
        for d in devs:
            cls = _read(d / "class", "")
            if not cls.startswith("0x03"): continue
            vid = _read(d / "vendor", ""); did = _read(d / "device", "")
            drv = None
            try: drv = os.path.basename(os.readlink(d / "driver"))
            except OSError: pass
            vendor = vendors.get(vid, "other")
            out.append({"slot": d.name, "vendor": vendor, "device_id": did, "driver": drv,
                        "name": self._gpu_name(d.name, vendor, did), "runtime_pm": _read(d / "power" / "runtime_status"),
                        "path": str(d)})
        return out

    def _gpu_name(self, slot, vendor, did):
        if slot in self._gpu_names: return self._gpu_names[slot]
        name = None
        if str(self.root) == "/" and shutil.which("lspci"):
            try:
                r = subprocess.run(["lspci", "-mm", "-s", slot], capture_output=True, text=True, timeout=3)
                parts = re.findall(r'"([^"]*)"', r.stdout)
                if len(parts) >= 3: name = f"{parts[1].replace(' Corporation', '')} {parts[2]}"
            except (OSError, subprocess.SubprocessError):
                pass
        name = name or f"{vendor.upper()} GPU ({did})"
        self._gpu_names[slot] = name
        return name

    def gpu(self) -> dict:
        devices, procs = [], []
        for g in self.pci_gpus():
            d = {"name": g["name"], "vendor": g["vendor"], "driver": g["driver"], "slot": g["slot"], "runtime_pm": g["runtime_pm"],
                 "utilization": None, "mem_util": None, "vram_used": None, "vram_total": None, "vram_free": None,
                 "temp_c": None, "power_w": None, "power_limit_w": None, "clock_mhz": None, "max_clock_mhz": None,
                 "mem_clock_mhz": None, "pstate": None, "fan_pct": None, "status": "ok", "note": None, "source": None}
            if g["vendor"] == "nvidia":
                if g["driver"] != "nvidia":
                    d["status"] = "unavailable"
                    d["note"] = (self._nvidia_diagnosis() if not g["driver"] else
                                 f"Bound to '{g['driver']}', not the NVIDIA driver; nvidia-smi metrics unavailable.")
                elif not self.nvidia_smi:
                    d["status"] = "unavailable"; d["note"] = "nvidia-smi not installed."
                else:
                    self._nvidia(d, procs)
            elif g["vendor"] == "intel":
                drm = self._drm_for(g["path"])
                if drm:
                    d["clock_mhz"] = _int(_read(drm / "gt_act_freq_mhz")) or _int(_read(drm / "gt_cur_freq_mhz"))
                    d["max_clock_mhz"] = _int(_read(drm / "gt_max_freq_mhz"))
                    d["source"] = "/sys/class/drm (i915)"
                d["status"] = "partial"
                d["note"] = "Intel integrated GPU: busy % needs perf/root (intel_gpu_top); shares system RAM, no dedicated VRAM."
            elif g["vendor"] == "amd":
                dev = Path(g["path"])
                d["utilization"] = _int(_read(dev / "gpu_busy_percent"))
                d["vram_used"] = _int(_read(dev / "mem_info_vram_used")); d["vram_total"] = _int(_read(dev / "mem_info_vram_total"))
                if d["vram_used"] is not None and d["vram_total"]: d["vram_free"] = d["vram_total"] - d["vram_used"]
                d["source"] = "/sys (amdgpu)"; d["status"] = "partial" if d["utilization"] is None else "ok"
            devices.append(d)
        return {"devices": devices, "processes": procs}

    def _nvidia_diagnosis(self) -> str:
        """Cached for 10 minutes: the diagnosis scans /lib/modules and DKMS state, which only changes on driver installs."""
        c = getattr(self, "_nv_diag", None)
        if c and time.time() - c[0] < 600: return c[1]
        msg = self._nvidia_diagnosis_uncached()
        self._nv_diag = (time.time(), msg)
        return msg

    def _nvidia_diagnosis_uncached(self) -> str:
        """Explain (read-only) why no NVIDIA driver is bound: module missing for the running kernel, DKMS build failure, etc."""
        base = "NVIDIA driver not loaded (no kernel driver bound to this GPU), so utilization, VRAM, temperature and power are unavailable."
        try:
            kernel = _stdlib_platform.release()
            mods = self.p(f"/lib/modules/{kernel}")
            have = any(mods.rglob("nvidia.ko*")) if mods.exists() else False
            dk = self.p("/var/lib/dkms")
            built = sorted({k.name for d in dk.glob("nvidia*/*/") for k in d.iterdir()
                            if k.is_dir() and re.match(r"\d+\.\d+", k.name)}) if dk.exists() else []
            failed = False
            for log in dk.glob("nvidia*/*/build/make.log"):
                head = log.read_text(errors="replace")[:300]
                if kernel in head and "Error" in log.read_text(errors="replace")[-2000:]: failed = True
            if have:
                return base + f" The nvidia module exists for kernel {kernel} but is not loaded (it needs `sudo modprobe nvidia`)."
            msg = base + f" No nvidia kernel module exists for the running kernel {kernel}"
            if failed: msg += " — the DKMS build of the NVIDIA driver failed for this kernel"
            if built: msg += f"; DKMS has it built only for: {', '.join(built)}"
            return msg + ". Fix (needs root): boot one of those kernels, or install an NVIDIA driver version that supports this kernel."
        except Exception:
            return base

    def _drm_for(self, pci_path):
        drm = Path(pci_path) / "drm"
        try:
            for c in drm.iterdir():
                if c.name.startswith("card"): return c
        except OSError: pass
        return None

    def _nvidia(self, d, procs):
        if time.time() < self._nv_fail_until:
            d["status"] = "unavailable"; d["note"] = "nvidia-smi failed recently; retrying in a few minutes."; return
        q = "name,utilization.gpu,utilization.memory,memory.used,memory.total,memory.free,temperature.gpu,power.draw,power.limit,clocks.sm,clocks.max.sm,clocks.mem,pstate,fan.speed"
        try:
            r = subprocess.run([self.nvidia_smi, f"--query-gpu={q}", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
            if r.returncode != 0: raise RuntimeError((r.stdout + r.stderr).strip()[:200])
            f = [x.strip() for x in r.stdout.splitlines()[0].split(",")]
            num = lambda v: None if (not v or "N/A" in v or "Not Supported" in v) else float(v)
            mib = lambda v: None if num(v) is None else int(num(v) * 1048576)
            d.update(name=f[0] or d["name"], utilization=num(f[1]), mem_util=num(f[2]), vram_used=mib(f[3]), vram_total=mib(f[4]),
                     vram_free=mib(f[5]), temp_c=num(f[6]), power_w=num(f[7]), power_limit_w=num(f[8]), clock_mhz=num(f[9]),
                     max_clock_mhz=num(f[10]), mem_clock_mhz=num(f[11]), pstate=f[12] or None, fan_pct=num(f[13]), source="nvidia-smi")
            r2 = subprocess.run([self.nvidia_smi, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=5)
            for line in r2.stdout.splitlines():
                p = [x.strip() for x in line.split(",")]
                if len(p) == 2 and p[0].isdigit():
                    procs.append({"pid": int(p[0]), "gpu_mem": mib(p[1])})
        except Exception as e:
            self._nv_fail_until = time.time() + 300
            d["status"] = "unavailable"; d["note"] = f"nvidia-smi failed: {str(e)[:160]}"

    # ---- battery / power
    def battery(self) -> dict | None:
        base = self.p("/sys/class/power_supply")
        try: entries = sorted(base.iterdir())
        except OSError: return None
        ac = None; bats = []
        for e in entries:
            t = _read(e / "type")
            if t == "Mains": ac = _read(e / "online") == "1"
            elif t == "Battery" and _read(e / "scope") != "Device":
                bats.append(e)
        if not bats: return {"present": False, "ac_online": ac}
        b = bats[0]
        g = lambda k: _int(_read(b / k))
        volt = g("voltage_now")
        e_now, e_full, e_design = g("energy_now"), g("energy_full"), g("energy_full_design")
        unit = "Wh"
        if e_now is None and g("charge_now") is not None:
            unit = "Ah"; e_now, e_full, e_design = g("charge_now"), g("charge_full"), g("charge_full_design")
        power_w = None
        if g("power_now") is not None: power_w = g("power_now") / 1e6
        elif g("current_now") is not None and volt: power_w = g("current_now") * volt / 1e12
        status = _read(b / "status")
        secs = None
        if power_w and power_w > 0.05 and e_now is not None:
            rate = power_w if unit == "Wh" else (power_w / (volt / 1e6) if volt else None)
            if rate:
                if status == "Discharging": secs = int(e_now / 1e6 / rate * 3600)
                elif status == "Charging" and e_full: secs = int(max(0, e_full - e_now) / 1e6 / rate * 3600)
        cyc = g("cycle_count")
        return {"present": True, "name": b.name, "percent": g("capacity"), "status": status, "ac_online": ac,
                "power_w": round(power_w, 2) if power_w is not None else None, "seconds_remaining": secs,
                "health_pct": _pct(e_full, e_design) if e_full and e_design else None,
                "full_capacity": e_full, "design_capacity": e_design, "capacity_unit": unit,
                "voltage_v": round(volt / 1e6, 2) if volt else None,
                "cycle_count": cyc if cyc else None,
                "cycle_count_note": "Firmware reports 0 (not supported)" if cyc == 0 else None,
                "technology": _read(b / "technology"), "manufacturer": _read(b / "manufacturer"), "model": _read(b / "model_name")}

    # ---- CPU extras
    def throttle(self) -> dict | None:
        base = self.p("/sys/devices/system/cpu")
        core = pkg = core_ms = pkg_ms = 0; found = False
        try: cpus = [c for c in base.iterdir() if re.fullmatch(r"cpu\d+", c.name)]
        except OSError: return None
        pkgs_seen = set()
        for c in cpus:
            tdir = c / "thermal_throttle"
            v = _int(_read(tdir / "core_throttle_count"))
            if v is None: continue
            found = True; core += v
            core_ms = max(core_ms, _int(_read(tdir / "core_throttle_total_time_ms")) or 0)
            pid_ = _read(c / "topology" / "physical_package_id", "0")
            if pid_ not in pkgs_seen:
                pkgs_seen.add(pid_); pkg += _int(_read(tdir / "package_throttle_count")) or 0
                pkg_ms += _int(_read(tdir / "package_throttle_total_time_ms")) or 0
        return {"core_events": core, "package_events": pkg, "core_time_ms": core_ms, "package_time_ms": pkg_ms} if found else None

    def thermal_extras(self) -> dict:
        """Thermal zones (with trip points), cooling-device states, CPU power policy, fans. All read-only sysfs."""
        zones = []
        for z in sorted(self.p("/sys/class/thermal").glob("thermal_zone*")):
            t = _int(_read(z / "temp"))
            trips = []
            for tp in sorted(z.glob("trip_point_*_temp")):
                v = _int(_read(tp))
                if v is None or v <= -273000: continue
                trips.append({"type": _read(tp.with_name(tp.name.replace("_temp", "_type"))), "temp_c": v / 1000})
            zones.append({"name": _read(z / "type"), "temp_c": t / 1000 if t is not None else None, "trips": trips,
                          "policy": _read(z / "policy")})
        cooling: dict[str, dict] = {}
        for c in sorted(self.p("/sys/class/thermal").glob("cooling_device*")):
            typ = _read(c / "type") or c.name
            cur, mx = _int(_read(c / "cur_state")), _int(_read(c / "max_state"))
            e = cooling.setdefault(typ, {"type": typ, "devices": 0, "active": 0, "max_state": mx, "max_cur_state": 0})
            e["devices"] += 1
            if cur: e["active"] += 1; e["max_cur_state"] = max(e["max_cur_state"], cur)
        cpu0 = self.p("/sys/devices/system/cpu/cpu0/cpufreq")
        no_turbo = _read(self.p("/sys/devices/system/cpu/intel_pstate/no_turbo"))
        fans = []
        for h in sorted(self.p("/sys/class/hwmon").glob("hwmon*")):
            for f in sorted(h.glob("fan*_input")):
                fans.append({"chip": _read(h / "name"), "label": _read(f.with_name(f.name.replace("_input", "_label"))) or f.name[:-6],
                             "rpm": _int(_read(f))})
        rapl = self.p("/sys/class/powercap/intel-rapl:0/energy_uj")
        return {"zones": zones, "cooling": list(cooling.values()),
                "policy": {"governor": _read(cpu0 / "scaling_governor"), "epp": _read(cpu0 / "energy_performance_preference"),
                           "turbo": None if no_turbo is None else no_turbo == "0", "driver": _read(cpu0 / "scaling_driver"),
                           "platform_profile": _read(self.p("/sys/firmware/acpi/platform_profile"))},
                "fans": fans,
                "fans_note": None if fans else "Fan speed is not exposed by this laptop's firmware to Linux (some vendors need an extra kernel module).",
                "package_power_w": None,
                "package_power_note": "CPU package power (Intel RAPL energy counter) is readable by root only on this kernel." if rapl.exists() and not os.access(rapl, os.R_OK) else
                                      ("Intel RAPL not present." if not rapl.exists() else None),
                "_rapl": str(rapl) if rapl.exists() and os.access(rapl, os.R_OK) else None}

    def block_devices(self) -> list[dict]:
        out = []
        base = self.p("/sys/block")
        try: devs = sorted(base.iterdir())
        except OSError: return out
        for d in devs:
            n = d.name
            if n.startswith(("ram", "zram", "dm-", "md")): continue
            size = (_int(_read(d / "size")) or 0) * 512
            real = ""
            try: real = os.path.realpath(d)
            except OSError: pass
            tran = "usb" if "/usb" in real else "nvme" if n.startswith("nvme") else "virtual" if n.startswith("loop") or "/virtual/" in real else "sata/scsi" if n.startswith("sd") else None
            if n.startswith("loop") and size == 0: continue
            parts = sorted(p.name for p in d.iterdir() if p.name.startswith(n) and (p / "partition").exists()) if d.exists() else []
            out.append({"name": n, "size": size, "model": (_read(d / "device" / "model") or "").strip() or None,
                        "vendor": (_read(d / "device" / "vendor") or "").strip() or None,
                        "removable": _read(d / "removable") == "1" or tran == "usb", "rotational": _read(d / "queue" / "rotational") == "1",
                        "transport": tran, "partitions": parts, "loop": n.startswith("loop"),
                        "health": None,
                        "health_note": "SMART health needs root smartctl; intentionally not queried (read-only, non-invasive)."})
        return out

    # ---- memory pressure (PSI)
    def pressure(self) -> dict:
        psi = {}
        for res in ("memory", "cpu", "io"):
            txt = _read(self.p(f"/proc/pressure/{res}"))
            if txt:
                for line in txt.splitlines():
                    kind, *kv = line.split()
                    vals = dict(x.split("=") for x in kv)
                    psi[f"{res}_{kind}_avg10"] = float(vals.get("avg10", 0))
        return psi

    # ---- processes: one read of /proc/<pid>/stat each (psutil.process_iter was ~9x slower)
    _users: dict = {}

    def _user(self, uid):
        u = self._users.get(uid)
        if u is None:
            try:
                import pwd; u = pwd.getpwuid(uid).pw_name
            except (KeyError, ImportError): u = str(uid)
            self._users[uid] = u
        return u

    def list_processes(self, now: float) -> list[dict]:
        proc = self.p("/proc")
        myuid = os.getuid()
        cmds = self.__dict__.setdefault("_cmds", {})
        out, alive = [], set()
        try: pids = [int(n) for n in os.listdir(proc) if n.isdigit()]
        except OSError: pids = []
        for pid in pids:
            try:
                with open(f"{proc}/{pid}/stat", "rb") as f: raw = f.read().decode("utf-8", "replace")
                uid = os.stat(f"{proc}/{pid}").st_uid
            except OSError:
                continue
            lp, rp = raw.find("("), raw.rfind(")")
            if lp < 0 or rp < 0: continue
            comm = raw[lp + 1:rp]; fl = raw[rp + 2:].split()
            try:
                state, ppid = fl[0], int(fl[1]); ticks = int(fl[11]) + int(fl[12])
                threads, start_t, rss = int(fl[17]), int(fl[19]), int(fl[21]) * PAGE
            except (IndexError, ValueError):
                continue
            key = (pid, start_t)
            alive.add(key)
            if key not in cmds:       # the command line is read once per process lifetime
                cmd = None
                try:
                    with open(f"{proc}/{pid}/cmdline", "rb") as f:
                        cmd = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a] or None
                except OSError: pass
                cmds[key] = cmd
            io = None
            if uid == myuid:          # other users' I/O counters need root
                try:
                    with open(f"{proc}/{pid}/io", "rb") as f: d = dict(l.split(b": ") for l in f.read().splitlines() if b": " in l)
                    io = (int(d[b"read_bytes"]), int(d[b"write_bytes"]))
                except (OSError, KeyError, ValueError):
                    pass
            out.append({"pid": pid, "ppid": ppid, "name": comm, "uid": uid, "user": self._user(uid),
                        "status": _STATUS.get(state, state), "cpu_s": ticks / CLK_TCK, "rss": rss, "threads": threads,
                        "start": BOOT + start_t / CLK_TCK, "cmd": cmds[key], "io": io, "start_key": start_t})
        if len(cmds) > len(alive) * 2 + 100:
            for k in [k for k in cmds if k not in alive]: del cmds[k]
        return out

    # ---- network (iw / ip / ss / ping); `run` is injectable for tests
    def wifi_iface(self) -> str | None:
        try:
            for n in sorted(os.listdir("/sys/class/net")):
                if os.path.isdir(f"/sys/class/net/{n}/wireless"): return n
        except OSError:
            pass
        return None

    def wifi_link(self, iface, run: Runner = run_cmd) -> dict:
        iw = which("iw")
        return parse_iw_link(run([iw, "dev", iface, "link"], 5)) if (iface and iw) else {"connected": False}

    def default_route(self, run: Runner = run_cmd):
        m = re.search(r"default via (\S+) dev (\S+)", run(["ip", "-4", "route", "show", "default"], 5))
        return (m.group(2), m.group(1)) if m else (None, None)

    def ping(self, host, run: Runner = run_cmd):
        ping = which("ping")
        if not ping: return None, None
        return parse_ping(run([ping, "-n", "-q", "-c", "3", "-i", "0.2", "-W", "1", host], 6))

    def tcp_connections(self, run: Runner = run_cmd) -> dict:
        ss = which("ss")
        return parse_ss(run([ss, "-tinepH", "state", "established"], 5)) if ss else {}

    def lan_neighbours(self, iface, run: Runner = run_cmd):
        return parse_neigh(run(["ip", "-4", "neigh", "show", "dev", iface], 5))

    # ---- notifications
    def notify(self, title, body="", severity="normal", icon=None) -> bool:
        exe = shutil.which("notify-send")
        if not exe: return False
        argv = [exe, "-a", "Laptop Monitor", "-u", "critical" if severity == "critical" else "normal"]
        if icon: argv += ["-i", icon]
        # the body is Pango/HTML markup for most notification daemons (the summary is plain text): escape it
        argv += [title] + ([html.escape(body)] if body else [])
        try:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); return True
        except OSError:
            return False

    # ---- systemd user service (no root)
    def service_name(self) -> str: return UNIT

    def _systemd(self) -> bool:
        return bool(shutil.which("systemctl")) and subprocess.run(["systemctl", "--user", "show-environment"],
                                                                  capture_output=True).returncode == 0

    def _unit_path(self) -> Path:
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / UNIT

    @staticmethod
    def unit_text(settings, python: str) -> str:
        return f"""[Unit]
Description=Laptop Monitor (dashboard on 127.0.0.1:{settings.port})
After=default.target
StartLimitIntervalSec=300
StartLimitBurst=10

[Service]
Type=simple
WorkingDirectory={settings.root}
Environment=PYTHONPATH={settings.root}/backend
Environment=PYTHONUNBUFFERED=1
ExecStart={python} -m ccc.cli serve
Restart=on-failure
RestartSec=3
TimeoutStopSec=20
KillSignal=SIGTERM
# low footprint: user service, no root, capped memory, background CPU/IO priority
MemoryMax=400M
Nice=5
IOSchedulingClass=idle
NoNewPrivileges=yes
StandardOutput=null
StandardError=journal

[Install]
WantedBy=default.target
"""

    def service_status(self) -> dict:
        if not self._systemd(): return {"supported": False, "installed": False, "active": False, "detail": "systemd user session not available"}
        r = subprocess.run(["systemctl", "--user", "is-active", UNIT], capture_output=True, text=True)
        return {"supported": True, "installed": self._unit_path().exists(), "active": r.stdout.strip() == "active", "detail": r.stdout.strip()}

    def service_install(self, settings, python, enable=True) -> dict:
        if not self._systemd(): return {"ok": False, "detail": "systemd user session not available"}
        p = self._unit_path(); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.unit_text(settings, python))
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        if enable: subprocess.run(["systemctl", "--user", "enable", UNIT], check=False)
        return {"ok": True, "detail": str(p)}

    def service_uninstall(self) -> dict:
        if self._systemd(): subprocess.run(["systemctl", "--user", "disable", "--now", UNIT], check=False, capture_output=True)
        self._unit_path().unlink(missing_ok=True)
        if self._systemd(): subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        return {"ok": True, "detail": "removed"}

    def service_control(self, action: str) -> dict:
        if action not in ("start", "stop", "restart") or not self._systemd(): return {"ok": False, "detail": UNAVAILABLE}
        r = subprocess.run(["systemctl", "--user", action, UNIT], capture_output=True, text=True)
        return {"ok": r.returncode == 0, "detail": (r.stderr or r.stdout).strip()}


# Hardware: the old name, kept as an alias
Hardware = LinuxPlatform
