"""OS abstraction layer: `get_platform()` returns the implementation for sys.platform (cached)."""
from __future__ import annotations
import sys

from .base import Platform, UNAVAILABLE  # noqa: F401

_cache: dict[str, Platform] = {}


def platform_class(plat: str | None = None) -> type[Platform]:
    plat = plat or sys.platform
    if plat.startswith("linux"):
        from .linux import LinuxPlatform; return LinuxPlatform
    if plat.startswith("win") or plat == "cygwin":
        from .windows import WindowsPlatform; return WindowsPlatform
    if plat == "darwin":
        from .macos import MacPlatform; return MacPlatform
    from .base import Platform as P
    return P


def get_platform(plat: str | None = None) -> Platform:
    key = plat or sys.platform
    if key not in _cache:
        _cache[key] = platform_class(key)()
    return _cache[key]
