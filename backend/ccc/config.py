"""Settings, paths and validation. Settings come from <config dir>/settings.json (optional) + env overrides."""
from __future__ import annotations
import json, os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import paths

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PRICING = Path(__file__).resolve().parent / "data" / "pricing.json"
DEFAULT_DIST = Path(os.environ.get("CCC_FRONTEND_DIST") or REPO_ROOT / "frontend" / "dist")

DEFAULTS = {
    "port": 8765, "host": "127.0.0.1", "claude_dir": "~/.claude", "timezone": "local",
    "retention_days": 0, "backup_keep": 7, "collect_session_titles": False,
    "desktop_notifications": False, "alert_thresholds_pct": [50, 75, 90, 95],
    "spike_multiplier": 3.0, "model_dominance_pct": 80,
    "sys_minute_retention_days": 14, "sys_hourly_retention_days": 365, "proc_retention_days": 7,
    "remote_hosts": [], "remote_url": "", "laptop_name": "",
    "share_dir": "~/Downloads", "upload_max_gb": 4, "upload_min_free_gb": 3,
    # optional data plan tracking: 0 = off
    "data_cap_gb": 0, "data_alert_gb": 0, "billing_day": 1,
}
SETTING_TYPES = {
    "port": int, "host": str, "claude_dir": str, "timezone": str, "retention_days": int, "backup_keep": int,
    "collect_session_titles": bool, "desktop_notifications": bool, "alert_thresholds_pct": list,
    "spike_multiplier": (int, float), "model_dominance_pct": (int, float),
    "sys_minute_retention_days": int, "sys_hourly_retention_days": int, "proc_retention_days": int,
    "remote_hosts": list, "remote_url": str, "laptop_name": str,
    "share_dir": str, "upload_max_gb": (int, float), "upload_min_free_gb": (int, float),
    "data_cap_gb": (int, float), "data_alert_gb": (int, float), "billing_day": int,
}
RESTART_KEYS = {"port", "host", "claude_dir", "remote_hosts"}
REMOTE_URL_RE = r"^https?://[a-z0-9.-]+(:[0-9]{1,5})?/?$"
# A remote host is a name a trusted local reverse proxy (tailscale serve) forwards as the Host header.
# Requests carrying one need a device bearer token and are read-only except uploads/pairing; see api.Security.
REMOTE_HOST_RE = r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:[0-9]{1,5})?$"


def resolve_tz_name(name: str) -> str:
    """Resolve 'local' to an IANA name; fall back to UTC."""
    if name and name != "local":
        try:
            ZoneInfo(name)
            return name
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown timezone {name!r}")
    cands = [os.environ.get("TZ", "")]
    try:
        cands.append(Path("/etc/timezone").read_text().strip())
    except OSError:
        pass
    try:
        link = os.readlink("/etc/localtime")
        if "zoneinfo/" in link:
            cands.append(link.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    for c in cands:
        if c:
            try:
                ZoneInfo(c.lstrip(":"))
                return c.lstrip(":")
            except Exception:
                pass
    return "UTC"


def validate_settings(d: dict) -> tuple[dict, list[str]]:
    clean, errors = {}, []
    for k, v in d.items():
        if k not in DEFAULTS:
            errors.append(f"unknown setting {k}")
            continue
        t = SETTING_TYPES[k]
        if t is int and isinstance(v, bool):
            errors.append(f"{k}: expected integer"); continue
        if not isinstance(v, t) or (t is not bool and isinstance(v, bool)):
            errors.append(f"{k}: wrong type"); continue
        if k == "port" and not (1 <= v <= 65535): errors.append("port out of range"); continue
        if k in ("retention_days", "backup_keep") and v < 0: errors.append(f"{k} must be >= 0"); continue
        if k in ("sys_minute_retention_days", "sys_hourly_retention_days", "proc_retention_days") and not (1 <= v <= 3650):
            errors.append(f"{k} must be between 1 and 3650"); continue
        if k == "alert_thresholds_pct":
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 < x <= 100 for x in v):
                errors.append("alert_thresholds_pct must be numbers in (0,100]"); continue
        if k in ("spike_multiplier", "model_dominance_pct") and v <= 0: errors.append(f"{k} must be > 0"); continue
        if k == "remote_hosts":
            import re as _re
            if not all(isinstance(x, str) and _re.match(REMOTE_HOST_RE, x) and not x.startswith(("127.", "localhost")) for x in v):
                errors.append("remote_hosts must be lowercase host names like laptop.tailnet.ts.net"); continue
        if k == "remote_url" and v and not __import__("re").match(REMOTE_URL_RE, v): errors.append("remote_url must look like https://laptop.tailnet.ts.net"); continue
        if k == "laptop_name" and len(v) > 60: errors.append("laptop_name too long"); continue
        if k == "share_dir" and not v.strip(): errors.append("share_dir must not be empty"); continue
        if k in ("upload_max_gb", "upload_min_free_gb") and not ((0 < v if k == "upload_max_gb" else 0 <= v) and v <= 1_000_000):
            errors.append(f"{k} out of range"); continue
        if k in ("data_cap_gb", "data_alert_gb") and not (0 <= v <= 1_000_000): errors.append(f"{k} must be between 0 (off) and 1000000"); continue
        if k == "billing_day" and not (1 <= v <= 28): errors.append("billing_day must be 1-28"); continue
        if k == "timezone":
            try: resolve_tz_name(v)
            except ValueError as e: errors.append(str(e)); continue
        clean[k] = v
    return clean, errors


@dataclass
class Settings:
    port: int = 8765
    host: str = "127.0.0.1"
    claude_dir_raw: str = "~/.claude"
    timezone: str = "local"
    retention_days: int = 0
    backup_keep: int = 7
    collect_session_titles: bool = False
    desktop_notifications: bool = False
    alert_thresholds_pct: list = field(default_factory=lambda: [50, 75, 90, 95])
    spike_multiplier: float = 3.0
    model_dominance_pct: float = 80
    sys_minute_retention_days: int = 14
    sys_hourly_retention_days: int = 365
    proc_retention_days: int = 7
    remote_hosts: list = field(default_factory=list)
    remote_url: str = ""
    laptop_name: str = ""
    share_dir: str = "~/Downloads"
    upload_max_gb: float = 4
    upload_min_free_gb: float = 3
    data_cap_gb: float = 0
    data_alert_gb: float = 0
    billing_day: int = 1
    root: Path = REPO_ROOT
    data_dir: Path = field(default_factory=paths.data_dir)
    config_path: Path = field(default_factory=lambda: paths.config_dir() / "settings.json")
    pricing_path: Path = DEFAULT_PRICING
    frontend_dist: Path = DEFAULT_DIST
    # internal knobs (tests may override)
    sweep_interval: float = 30.0
    debounce_ms: int = 300
    live_poll: float = 5.0

    @property
    def claude_module(self) -> bool:
        """Claude usage features are only active when Claude Code's projects dir exists on this machine."""
        return self.projects_dir.is_dir()
    @property
    def claude_dir(self) -> Path:
        return Path(os.path.expanduser(self.claude_dir_raw))
    @property
    def projects_dir(self) -> Path: return self.claude_dir / "projects"
    @property
    def sessions_dir(self) -> Path: return self.claude_dir / "sessions"
    @property
    def db_path(self) -> Path: return self.data_dir / "ccc.sqlite3"
    @property
    def token_path(self) -> Path: return self.data_dir / "token"
    @property
    def statusline_dir(self) -> Path: return self.data_dir / "statusline"
    @property
    def logs_dir(self) -> Path: return self.data_dir / "logs"
    @property
    def backups_dir(self) -> Path: return self.data_dir / "backups"
    @property
    def tz_name(self) -> str: return resolve_tz_name(self.timezone)
    @property
    def tz(self) -> ZoneInfo: return ZoneInfo(self.tz_name)

    def public(self) -> dict:
        return {"port": self.port, "host": self.host, "claude_dir": self.claude_dir_raw, "timezone": self.timezone,
                "retention_days": self.retention_days, "backup_keep": self.backup_keep,
                "collect_session_titles": self.collect_session_titles,
                "desktop_notifications": self.desktop_notifications,
                "alert_thresholds_pct": list(self.alert_thresholds_pct),
                "spike_multiplier": self.spike_multiplier, "model_dominance_pct": self.model_dominance_pct,
                "sys_minute_retention_days": self.sys_minute_retention_days,
                "sys_hourly_retention_days": self.sys_hourly_retention_days, "proc_retention_days": self.proc_retention_days,
                "remote_hosts": list(self.remote_hosts), "remote_url": self.remote_url, "laptop_name": self.laptop_name, "share_dir": self.share_dir,
                "upload_max_gb": self.upload_max_gb,
                "upload_min_free_gb": self.upload_min_free_gb,
                "data_cap_gb": self.data_cap_gb, "data_alert_gb": self.data_alert_gb, "billing_day": self.billing_day}

    def apply(self, d: dict) -> None:
        for k, v in d.items():
            setattr(self, "claude_dir_raw" if k == "claude_dir" else k, v)


def load_settings(root: Path | None = None, overrides: dict | None = None) -> Settings:
    """Load settings. Env: CCC_CONFIG_DIR, CCC_DATA_DIR, CCC_CLAUDE_DIR, CCC_FRONTEND_DIST override locations."""
    root = Path(root) if root else REPO_ROOT
    s = Settings(root=root, data_dir=paths.data_dir(), config_path=paths.config_dir() / "settings.json")
    raw = {}
    try:
        raw = json.loads(s.config_path.read_text())
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        raw = {}
    if os.environ.get("CCC_CLAUDE_DIR"): raw["claude_dir"] = os.environ["CCC_CLAUDE_DIR"]
    clean, _errs = validate_settings({k: v for k, v in raw.items() if k in DEFAULTS})
    s.apply(clean)
    if overrides:
        internal = {"sweep_interval", "debounce_ms", "live_poll", "data_dir", "frontend_dist", "pricing_path", "config_path"}
        pub = {k: v for k, v in overrides.items() if k not in internal}
        c2, e2 = validate_settings(pub)
        if e2: raise ValueError("; ".join(e2))
        s.apply(c2)
        for k in internal & overrides.keys():
            setattr(s, k, Path(overrides[k]) if k in ("data_dir", "frontend_dist", "pricing_path", "config_path") else overrides[k])
    return s


def save_settings(s: Settings, updates: dict) -> None:
    """Persist (atomic) the public settings to config/settings.json."""
    cur = {}
    try: cur = json.loads(s.config_path.read_text())
    except Exception: pass
    cur.update(updates)
    s.config_path.parent.mkdir(parents=True, exist_ok=True)
    import tempfile   # unique temp name: the server and the CLI (`remote on|off`) may save at the same time
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=s.config_path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(cur, indent=2)); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, s.config_path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def display_path(p: str | None) -> str | None:
    if not p: return p
    home = os.path.expanduser("~")
    if p == home: return "~"
    if p.startswith(home + os.sep): return "~" + p[len(home):]
    return p
