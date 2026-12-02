"""Per-OS user config/data directories (no root needed). Env vars override them (tests, portable installs):
CCC_CONFIG_DIR and CCC_DATA_DIR."""
from __future__ import annotations
import os, sys
from pathlib import Path

APP_DIR_LINUX = "laptop-monitor"
APP_DIR_DESKTOP = "Laptop Monitor"


def _platform(plat: str | None) -> str:
    return plat or sys.platform


def config_dir(plat: str | None = None, env=None, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("CCC_CONFIG_DIR"): return Path(env["CCC_CONFIG_DIR"]).expanduser()
    home = home or Path.home()
    p = _platform(plat)
    if p.startswith("win"):
        return Path(env.get("APPDATA") or home / "AppData" / "Roaming") / APP_DIR_DESKTOP
    if p == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_DESKTOP
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config") / APP_DIR_LINUX


def data_dir(plat: str | None = None, env=None, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("CCC_DATA_DIR"): return Path(env["CCC_DATA_DIR"]).expanduser()
    home = home or Path.home()
    p = _platform(plat)
    if p.startswith("win"):
        return Path(env.get("APPDATA") or home / "AppData" / "Roaming") / APP_DIR_DESKTOP
    if p == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_DESKTOP
    return Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / APP_DIR_LINUX
