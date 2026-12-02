"""Platform layer: selection by sys.platform, interface coverage, stubs never fake data, per-OS dirs."""
import inspect, os, sys
from pathlib import Path
import pytest
from ccc import paths
from ccc.platform import get_platform, platform_class
from ccc.platform.base import Platform, UNAVAILABLE
from ccc.platform.linux import LinuxPlatform
from ccc.platform.macos import MacPlatform
from ccc.platform.windows import WindowsPlatform

INTERFACE = ["system_info", "gpu", "battery", "throttle", "thermal_extras", "block_devices", "pressure", "temperatures",
             "list_processes", "free_space", "wifi_iface", "wifi_link", "default_route", "ping", "tcp_connections",
             "lan_neighbours", "notify", "service_status", "service_install", "service_uninstall", "service_control", "capabilities"]


@pytest.mark.parametrize("plat,cls", [("linux", LinuxPlatform), ("linux2", LinuxPlatform), ("win32", WindowsPlatform),
                                      ("cygwin", WindowsPlatform), ("darwin", MacPlatform)])
def test_selection_by_sys_platform(plat, cls):
    assert platform_class(plat) is cls and isinstance(get_platform(plat), cls)


def test_unknown_os_falls_back_to_generic_base():
    assert platform_class("freebsd14") is Platform


def test_current_platform_is_selected_by_default():
    assert type(get_platform()) is platform_class(sys.platform)


@pytest.mark.parametrize("cls", [LinuxPlatform, WindowsPlatform, MacPlatform, Platform])
def test_every_implementation_has_the_full_interface(cls):
    for m in INTERFACE:
        assert callable(getattr(cls, m)), (cls, m)
    caps = cls().capabilities()
    assert set(caps) == set(Platform.FEATURES)


@pytest.mark.parametrize("cls", [Platform, WindowsPlatform, MacPlatform])
def test_nothing_is_invented_when_the_os_tools_return_nothing(cls):
    """With every external command returning '' (tool missing / failing) the collectors report 'unavailable', never numbers."""
    p = cls()
    empty = lambda *a, **k: ""
    caps = p.capabilities()
    assert caps["cpu"] and caps["memory"] and not caps["per_app_traffic"] and not caps["gpu"] and not caps["throttle"]
    assert p.wifi_link("wlan0", empty).get("connected") is False
    assert p.lan_neighbours("eth0", empty) == [] and p.default_route(empty) == (None, None) and p.ping("1.1.1.1", empty) == (None, None)
    assert p.gpu()["devices"] == [] and p.throttle() is None and p.pressure() == {}
    info = p.system_info()
    assert info["hostname"] and info["threads"] and info["ram_total"] > 0     # real psutil values
    me = next(x for x in p.list_processes(0) if x["pid"] == os.getpid())
    assert me["rss"] > 0 and me["name"]


def test_generic_platform_has_no_service_or_notifications():
    p = Platform()
    assert p.notify("x") is False and p.service_status()["supported"] is False and p.service_install(None, "py")["ok"] is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux collectors")
def test_linux_process_scan_matches_current_process():
    p = LinuxPlatform()
    me = next(x for x in p.list_processes(0) if x["pid"] == os.getpid())
    assert me["cmd"] and me["rss"] > 0 and me["user"] and me["start"] > 0 and me["cpu_s"] >= 0 and me["io"] is not None


def test_system_monitor_runs_through_the_platform_layer(tmp_path):
    from conftest import Env
    from ccc.db import connect
    from ccc.sysmon import SystemMonitor
    env = Env(tmp_path)
    class Fake(WindowsPlatform):
        def pressure(self): return {"memory_some_avg10": 1.5}
    m = SystemMonitor(env.settings, lambda: connect(env.settings.db_path), hw=Fake())
    m.info = m.hw.system_info()
    m.tick(); m._read_procs(__import__("time").time())
    assert m.latest["pressure"] == {"memory_some_avg10": 1.5} and m.procs and m.latest["cpu"]["total"] is not None


def test_netmon_uses_platform_collectors(tmp_path):
    from ccc.db import connect, open_db
    from ccc.netmon import NetMonitor
    db = tmp_path / "n.sqlite3"; open_db(db).close()
    calls = []
    class P(Platform):
        SUPPORTED = frozenset({"per_app_traffic"})
        def wifi_iface(self): return "wl0"
        def wifi_link(self, iface, run=None): calls.append("wifi"); return {"connected": True, "ssid": "Net", "signal_dbm": -50}
        def default_route(self, run=None): return "wl0", "10.0.0.1"
        def ping(self, host, run=None): calls.append(host); return 5.0, 0.0
    m = NetMonitor(lambda: connect(db), None, platform=P(), sweep=False)
    m.sample_link(1_800_000_000.0)
    assert m.wifi["ssid"] == "Net" and m.wifi["gateway"] == "10.0.0.1" and calls[0] == "wifi" and "10.0.0.1" in calls and m.quality[-1]["gw_ms"] == 5.0
    m.sample_apps(1_800_000_000.0)   # per-app traffic unsupported -> quietly nothing
    assert m.apps_now == []


# ---------------------------------------------------------------- per-OS config/data dirs
def test_per_os_dirs(tmp_path):
    h = tmp_path
    assert paths.config_dir("linux", {}, h) == h / ".config" / "laptop-monitor"
    assert paths.data_dir("linux", {}, h) == h / ".local" / "share" / "laptop-monitor"
    assert paths.config_dir("linux", {"XDG_CONFIG_HOME": "/x"}, h) == Path("/x/laptop-monitor")
    assert paths.config_dir("darwin", {}, h) == h / "Library" / "Application Support" / "Laptop Monitor"
    assert paths.data_dir("darwin", {}, h) == h / "Library" / "Application Support" / "Laptop Monitor"
    assert paths.config_dir("win32", {"APPDATA": "C:/Users/u/AppData/Roaming"}, h) == Path("C:/Users/u/AppData/Roaming") / "Laptop Monitor"
    assert paths.data_dir("win32", {}, h) == h / "AppData" / "Roaming" / "Laptop Monitor"


def test_env_overrides_dirs(tmp_path):
    env = {"CCC_CONFIG_DIR": str(tmp_path / "c"), "CCC_DATA_DIR": str(tmp_path / "d")}
    assert paths.config_dir("linux", env) == tmp_path / "c" and paths.data_dir("win32", env) == tmp_path / "d"
