"""Windows platform: parsers run against SYNTHETIC samples written from the documented output format of the Windows tools
(not captured from a real PC), and the service / notification code runs against fake command runners on this Linux box.
Real Windows runs happen on the CI windows runner."""
import json
import pytest
from ccc.platform import windows as W
from ccc.platform.windows import WindowsPlatform

NETSH = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201 160MHz
    GUID                   : 11111111-2222-3333-4444-555555555555
    Physical address       : aa:bb:cc:dd:ee:ff
    State                  : connected
    SSID                   : HomeNet
    BSSID                  : 11-22-33-44-55-66
    Network type           : Infrastructure
    Radio type             : 802.11ax
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Connection mode        : Auto Connect
    Channel                : 44
    Receive rate (Mbps)    : 1201
    Transmit rate (Mbps)   : 1080
    Signal                 : 87%
    Profile                : HomeNet
"""
NETSH_DOWN = """
    Name                   : Wi-Fi
    State                  : disconnected
"""
ROUTE = """
===========================================================================
IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.0.2.1     192.0.2.50     35
          0.0.0.0          0.0.0.0      198.51.100.1  198.51.100.9   20
        127.0.0.0        255.0.0.0         On-link         127.0.0.1    331
===========================================================================
"""
PING_OK = """
Pinging 1.1.1.1 with 32 bytes of data:
Reply from 1.1.1.1: bytes=32 time=14ms TTL=57

Ping statistics for 1.1.1.1:
    Packets: Sent = 1, Received = 1, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = 14ms, Maximum = 14ms, Average = 14ms
"""
PING_LOST = """
Pinging 1.1.1.1 with 32 bytes of data:
Request timed out.

Ping statistics for 1.1.1.1:
    Packets: Sent = 1, Received = 0, Lost = 1 (100% loss),
"""
PING_UNREACH = """
Pinging 10.9.9.9 with 32 bytes of data:
Reply from 192.0.2.50: Destination host unreachable.

Ping statistics for 10.9.9.9:
    Packets: Sent = 1, Received = 1, Lost = 0 (0% loss),
"""
ARP = """
Interface: 192.0.2.50 --- 0x7
  Internet Address      Physical Address      Type
  192.0.2.1             aa-bb-cc-00-11-22     dynamic
  192.0.2.77            AA-BB-CC-00-11-33     dynamic
  192.0.2.255           ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static

Interface: 10.0.0.2 --- 0x9
  Internet Address      Physical Address      Type
  10.0.0.1              de-ad-be-ef-00-01     dynamic
"""


def test_netsh_parse_connected():
    d = W.parse_netsh_wlan(NETSH)
    assert d["connected"] and d["ssid"] == "HomeNet" and d["bssid"] == "11:22:33:44:55:66"
    assert d["quality_pct"] == 87 and d["signal_dbm"] is None          # Windows gives % only; dBm is never invented
    assert d["channel"] == 44 and d["band"] == "5 GHz" and d["standard"] == "Wi-Fi 6" and d["radio_type"] == "802.11ax"
    assert d["rx_mbps"] == 1201.0 and d["tx_mbps"] == 1080.0


def test_netsh_parse_disconnected_and_garbage():
    assert W.parse_netsh_wlan(NETSH_DOWN) == {"connected": False}
    assert W.parse_netsh_wlan("") == {"connected": False}
    assert W.parse_netsh_wlan("Der WLAN-AutoConfig-Dienst wird nicht ausgeführt.") == {"connected": False}


def test_route_print_picks_lowest_metric():
    assert W.parse_route_print(ROUTE) == ("198.51.100.9", "198.51.100.1")
    assert W.parse_route_print("nothing") == (None, None)


def test_ping_parse():
    assert W.parse_ping_windows(PING_OK) == (14.0, 0.0)
    assert W.parse_ping_windows(PING_LOST) == (None, 100.0)
    assert W.parse_ping_windows(PING_UNREACH) == (None, 100.0)       # a router's 'unreachable' reply is not an answer
    assert W.parse_ping_windows("") == (None, None)


def test_arp_parse_dynamic_only_and_section_filter():
    assert W.parse_arp_a(ARP) == [("192.0.2.1", "aa:bb:cc:00:11:22"), ("192.0.2.77", "aa:bb:cc:00:11:33"), ("10.0.0.1", "de:ad:be:ef:00:01")]
    assert W.parse_arp_a(ARP, "10.0.0.2") == [("10.0.0.1", "de:ad:be:ef:00:01")]
    assert len(W.parse_arp_a(ARP, "203.0.113.5")) == 3             # unknown own ip: don't drop everything


def test_temperature_parse_kelvin_tenths_and_rejects_nonsense():
    one = json.dumps({"InstanceName": "ACPI\\ThermalZone\\TZ00_0", "CurrentTemperature": 3182})   # 45.05 C
    t = W.parse_temperatures(one)
    assert t and t[0]["current"] == 45.1 and t[0]["label"] == "TZ00_0"
    assert len(W.parse_temperatures(json.dumps([{"CurrentTemperature": 3000}, {"CurrentTemperature": 10}]))) == 1
    assert W.parse_temperatures("") == [] and W.parse_temperatures("Access denied") == [] and W.parse_temperatures("{}") == []


def test_temperatures_unavailable_is_reported_and_retry_is_throttled(monkeypatch):
    monkeypatch.setattr(W.shutil, "which", lambda n: "powershell.exe" if n == "powershell" else None)
    calls = []
    p = WindowsPlatform(run=lambda argv, t=10: calls.append(argv) or "")
    assert p.temperatures() == [] and p.capabilities()["temperatures"] is False
    assert p.temperatures() == [] and len(calls) == 1             # no process spawn on every poll
    assert "-NoProfile" in calls[0] and "Get-CimInstance" in calls[0][-1] and "shell" not in str(calls[0]).lower().replace("powershell", "")


def test_temperatures_found(monkeypatch):
    monkeypatch.setattr(W.shutil, "which", lambda n: "powershell.exe")
    p = WindowsPlatform(run=lambda argv, t=10: json.dumps({"InstanceName": "x\\TZ", "CurrentTemperature": 3232}))
    assert p.temperatures()[0]["current"] == pytest.approx(50.0, abs=0.2) and p.capabilities()["temperatures"] is True


def test_platform_methods_use_argument_lists():
    seen = []
    def run(argv, timeout=10): seen.append((argv, timeout)); return ""
    p = WindowsPlatform()
    p.wifi_link("Wi-Fi", run); p.default_route(run); p.ping("1.2.3.4", run); p.lan_neighbours("nope", run)
    assert [a for a, _ in seen] == [["netsh", "wlan", "show", "interfaces"], ["route", "print", "-4", "0.0.0.0"],
                                    ["ping", "-n", "1", "-w", "1000", "1.2.3.4"], ["arp", "-a"]]
    assert all(isinstance(a, list) and t <= 10 for a, t in seen)


def test_capabilities_are_honest():
    c = WindowsPlatform().capabilities()
    assert c["wifi_link"] and c["lan_neighbours"] and c["service"] and c["notifications"]
    assert not c["per_app_traffic"] and not c["gpu"] and not c["throttle"]      # no byte counters / no data


def test_tcp_connections_degrades_without_admin(monkeypatch):
    import psutil
    def boom(kind): raise psutil.AccessDenied()
    monkeypatch.setattr(W.psutil, "net_connections", boom)
    assert WindowsPlatform().tcp_connections() == {}


def test_tcp_connections_filters_loopback_and_unknown_pid(monkeypatch):
    import psutil
    from collections import namedtuple
    A = namedtuple("A", "ip port"); C = namedtuple("C", "status laddr raddr pid")
    conns = [C("ESTABLISHED", A("192.0.2.5", 50000), A("203.0.113.9", 443), None),
             C("ESTABLISHED", A("127.0.0.1", 1), A("127.0.0.1", 2), 5),
             C("LISTEN", A("0.0.0.0", 80), (), 5)]
    monkeypatch.setattr(W.psutil, "net_connections", lambda kind: conns)
    assert WindowsPlatform().tcp_connections() == {("192.0.2.5:50000", "203.0.113.9:443", 0): ("other users", 0, 0)}


# ---- service: HKCU Run key through a fake registry (schtasks /SC ONLOGON needs admin for a standard account)
class FakeReg:
    def __init__(self): self.values = {}; self.fail = False
    def get(self, name):
        if self.fail: raise OSError("denied")
        return self.values.get(name)
    def set(self, name, value):
        if self.fail: raise OSError("denied")
        self.values[name] = value
    def delete(self, name): return self.values.pop(name, None) is not None


PY = r"C:\Users\x\AppData\Roaming\Laptop Monitor\venv\Scripts\python.exe"


def _win(monkeypatch, running=None, importable=True):
    running = running if running is not None else []
    spawned = []
    monkeypatch.setattr(WindowsPlatform, "_importable", lambda self, py: importable)
    monkeypatch.setattr(WindowsPlatform, "_running", lambda self: list(running))
    monkeypatch.setattr(W.psutil, "wait_procs", lambda procs, timeout: (procs, []))
    reg = FakeReg()
    p = WindowsPlatform(reg=reg, spawn=lambda argv, **kw: spawned.append((argv, kw)) or running.append(object()))
    return p, reg, spawned, running


def test_service_install_writes_only_the_hkcu_run_value(monkeypatch):
    p, reg, spawned, _ = _win(monkeypatch)
    assert p.service_status() == {"supported": True, "installed": False, "active": False, "detail": "not installed"}
    r = p.service_install(None, PY)
    assert r["ok"] and list(reg.values) == ["Laptop Monitor"]
    assert reg.values["Laptop Monitor"] == f'"{PY}" -m ccc.cli serve'          # quoted path (spaces), argument form
    assert "HKCU" in r["detail"] and W.RUN_KEY == r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert p.service_status()["installed"] and not p.service_status()["active"] and spawned == []   # install never starts it
    assert p.service_install(None, PY)["ok"] and len(reg.values) == 1                                   # idempotent


def test_service_control_start_stop_restart(monkeypatch):
    class Proc:
        def __init__(self): self.terminated = False
        def terminate(self): self.terminated = True
        def kill(self): pass
    p, reg, spawned, running = _win(monkeypatch)
    assert p.service_control("start") == {"ok": False, "detail": "not installed"}
    p.service_install(None, PY)
    assert p.service_control("start")["ok"] and spawned[0][0] == [PY, "-m", "ccc.cli", "serve"]
    kw = spawned[0][1]
    assert kw["creationflags"] & 0x08 and kw["creationflags"] & 0x08000000 and "shell" not in kw    # detached, no console
    assert p.service_status()["active"]
    assert p.service_control("start")["detail"] == "already running" and len(spawned) == 1
    running[:] = [Proc()]
    victim = running[0]
    assert p.service_control("stop")["ok"] and victim.terminated
    running.clear()
    assert p.service_control("restart")["ok"] and len(spawned) == 2
    assert p.service_control("explode")["ok"] is False


def test_service_uninstall_is_idempotent(monkeypatch):
    p, reg, _, _ = _win(monkeypatch)
    p.service_install(None, PY)
    assert p.service_uninstall() == {"ok": True, "detail": "removed"} and reg.values == {}
    assert p.service_uninstall() == {"ok": True, "detail": "not installed"}


def test_service_install_refuses_when_ccc_is_not_importable_or_too_long(monkeypatch):
    p, reg, _, _ = _win(monkeypatch, importable=False)
    r = p.service_install(None, PY)
    assert not r["ok"] and "install.ps1" in r["detail"] and reg.values == {}
    p, reg, _, _ = _win(monkeypatch)
    assert not p.service_install(None, "C:\\" + "x" * 300 + "\\python.exe")["ok"] and reg.values == {}


def test_service_status_when_registry_unavailable(monkeypatch):
    p, reg, _, _ = _win(monkeypatch)
    reg.fail = True
    assert p.service_status()["supported"] is False
    assert p.service_install(None, PY)["ok"] is False


def test_running_matches_only_our_server(monkeypatch):
    class P:
        def __init__(self, pid, cmd): self.info = {"pid": pid, "cmdline": cmd}
    procs = [P(1, ["pythonw.exe", "-m", "ccc.cli", "serve"]), P(2, ["python.exe", "-m", "ccc.cli", "start"]),
             P(3, None), P(W.os.getpid(), ["python", "-m", "ccc.cli", "serve"])]
    monkeypatch.setattr(W.psutil, "process_iter", lambda attrs: procs)
    assert [x.info["pid"] for x in WindowsPlatform(reg=FakeReg())._running()] == [1]


def test_netsh_new_labels_and_location_permission():
    assert W.parse_netsh_wlan(NETSH.replace("    BSSID ", "    AP BSSID "))["bssid"] == "11:22:33:44:55:66"
    d = W.parse_netsh_wlan("Network shell commands need location permission to access WLAN information.")
    assert d["connected"] is False and "Location" in d["note"]


def test_pythonw_preferred_when_present(tmp_path):
    (tmp_path / "python.exe").write_text(""); (tmp_path / "pythonw.exe").write_text("")
    assert W.pythonw_for(str(tmp_path / "python.exe")).endswith("pythonw.exe")
    assert W.pythonw_for("/usr/bin/python3") == "/usr/bin/python3"


def test_notify_passes_text_through_environment_not_code(monkeypatch):
    launched = {}
    monkeypatch.setattr(W.shutil, "which", lambda n: "powershell.exe")
    monkeypatch.setattr(W.subprocess, "Popen", lambda argv, **kw: launched.update(argv=argv, env=kw["env"], kw=kw))
    evil = "x'; Remove-Item -Recurse C:\\ ; '"
    assert WindowsPlatform().notify(evil, "<b>body</b>") is True
    assert evil not in " ".join(launched["argv"]) and launched["env"]["LM_TITLE"] == evil and launched["env"]["LM_BODY"] == "<b>body</b>"
    assert launched["argv"][:2] == ["powershell.exe", "-NoProfile"] and "shell" not in launched["kw"]


def test_notify_without_powershell_is_a_logged_noop(monkeypatch):
    monkeypatch.setattr(W.shutil, "which", lambda n: None)
    assert WindowsPlatform().notify("hi") is False


def test_run_cmd_adds_no_window_flag_only_on_windows(monkeypatch):
    from ccc.platform import base
    seen = {}
    monkeypatch.setattr(base.subprocess, "run", lambda argv, **kw: seen.update(kw) or type("R", (), {"stdout": "ok"})())
    monkeypatch.setattr(base.sys, "platform", "win32")
    base.run_cmd(["x"]); assert seen["creationflags"] == 0x08000000 and "shell" not in seen and seen["timeout"]
    seen.clear(); monkeypatch.setattr(base.sys, "platform", "linux")
    base.run_cmd(["x"]); assert "creationflags" not in seen
