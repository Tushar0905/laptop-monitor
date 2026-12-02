"""macOS platform: parsers run against SYNTHETIC samples written from the documented output format of the macOS tools (not
captured from a real Mac); service/notification code runs against fake runners on this Linux box. Real runs: CI macos runner."""
import json, plistlib
import pytest
from ccc.platform import macos as M
from ccc.platform.macos import MacPlatform

PMSET_CHARGING = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=4653155)\t78%; charging; 1:12 remaining present: true
"""
PMSET_DISCHARGE = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=4653155)\t61%; discharging; 3:40 remaining present: true
"""
PMSET_FULL = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=4653155)\t100%; charged; 0:00 remaining present: true
"""
PMSET_DESKTOP = "Now drawing from 'AC Power'\n"
ROUTE = """   route to: default
destination: default
       mask: default
    gateway: 192.0.2.1
  interface: en0
      flags: <UP,GATEWAY,DONE,STATIC,PRCLONING,GLOBAL>
"""
ARP = """? (192.0.2.1) at a:b:c:0:1:22 on en0 ifscope [ethernet]
? (192.0.2.77) at 3c:6:30:aa:bb:cc on en0 ifscope [ethernet]
? (192.0.2.9) at (incomplete) on en0 ifscope [ethernet]
? (192.0.2.255) at ff:ff:ff:ff:ff:ff on en0 ifscope [ethernet]
? (224.0.0.251) at 1:0:5e:0:0:fb on en0 ifscope permanent [ethernet]
? (10.0.0.4) at de:ad:be:ef:0:1 on bridge100 ifscope [bridge]
"""
LSOF = """COMMAND     PID USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
Google\\x20Chrome  812 me   25u  IPv4 0x1234      0t0  TCP 192.0.2.5:50123->203.0.113.9:443 (ESTABLISHED)
curl       900 me    7u  IPv4 0x5678      0t0  TCP 127.0.0.1:50000->127.0.0.1:8765 (ESTABLISHED)
ssh        901 me    3u  IPv6 0x9abc      0t0  TCP [2001:db8::1]:50001->[2001:db8::2]:22 (ESTABLISHED)
"""
AIRPORT = json.dumps({"SPAirPortDataType": [{"spairport_airport_interfaces": [
    {"_name": "awdl0"},
    {"_name": "en0", "spairport_current_network_information": {
        "_name": "HomeNet", "spairport_network_channel": "36 (5GHz, 80MHz)", "spairport_network_phymode": "802.11ax",
        "spairport_network_rate": 1200, "spairport_signal_noise": "-58 dBm / -92 dBm"}}]}]})
AIRPORT_REDACTED = AIRPORT.replace("HomeNet", "<redacted>")


def test_pmset():
    c = M.parse_pmset_batt(PMSET_CHARGING)
    assert c == {"present": True, "percent": 78.0, "ac_online": True, "status": "Charging", "seconds_remaining": 4320}
    d = M.parse_pmset_batt(PMSET_DISCHARGE)
    assert d["ac_online"] is False and d["status"] == "Discharging" and d["seconds_remaining"] == 3 * 3600 + 40 * 60
    assert M.parse_pmset_batt(PMSET_FULL)["status"] == "Full"
    assert M.parse_pmset_batt(PMSET_DESKTOP) is None and M.parse_pmset_batt("") is None


def test_route_get():
    assert M.parse_route_get(ROUTE) == ("en0", "192.0.2.1") and M.parse_route_get("") == (None, None)


def test_arp_normalises_macs_and_skips_junk():
    assert M.parse_arp_an(ARP, "en0") == [("192.0.2.1", "0a:0b:0c:00:01:22"), ("192.0.2.77", "3c:06:30:aa:bb:cc")]
    assert ("10.0.0.4", "de:ad:be:ef:00:01") in M.parse_arp_an(ARP)


def test_lsof():
    d = M.parse_lsof(LSOF)
    assert d[("192.0.2.5:50123", "203.0.113.9:443", 812)] == ("Google Chrome", 0, 0)
    assert len(d) == 2 and not any(k[2] == 900 for k in d)


def test_airport_json():
    d = M.parse_airport_json(AIRPORT, "en0")
    assert d["connected"] and d["ssid"] == "HomeNet" and d["channel"] == 36 and d["band"] == "5 GHz" and d["width_mhz"] == 80
    assert d["signal_dbm"] == -58 and d["quality_pct"] == 84 and d["standard"] == "Wi-Fi 6" and d["rx_mbps"] == 1200.0
    assert M.parse_airport_json(AIRPORT_REDACTED, "en0")["ssid"] is None        # privacy redaction is not a name
    assert M.parse_airport_json(AIRPORT, "en5") == {"connected": False}
    assert M.parse_airport_json("garbage") == {"connected": False}


def test_ipconfig_fallback_and_wifi_device():
    assert M.parse_ipconfig_summary("  SSID : HomeNet\n  Active : TRUE\n")["ssid"] == "HomeNet"
    assert M.parse_ipconfig_summary("")["connected"] is False
    assert M.parse_wifi_device("Hardware Port: Ethernet\nDevice: en5\n\nHardware Port: Wi-Fi\nDevice: en1\n") == "en1"


def test_wifi_link_is_cached_60s(monkeypatch):
    calls = []
    def run(argv, timeout=10): calls.append(argv); return AIRPORT
    p = MacPlatform()
    assert p.wifi_link("en0", run)["ssid"] == "HomeNet" and p.wifi_link("en0", run)["ssid"] == "HomeNet"
    assert calls == [["system_profiler", "SPAirPortDataType", "-json"]]
    t = M.time.monotonic()
    monkeypatch.setattr(M.time, "monotonic", lambda: t + 61)
    p.wifi_link("en0", run); assert len(calls) == 2


def test_temperatures_unavailable_with_a_reason():
    p = MacPlatform()
    assert p.temperatures() == [] and "root" in p.thermal_extras()["temperature_note"] and p.capabilities()["temperatures"] is False


def test_argument_lists():
    seen = []
    def run(argv, timeout=10): seen.append(argv); return ""
    p = MacPlatform(); p.default_route(run); p.ping("1.1.1.1", run); p.lan_neighbours("en0", run)
    assert seen == [["route", "-n", "get", "default"], ["ping", "-c", "1", "-t", "1", "1.1.1.1"], ["arp", "-an"]]


def test_ping_parse_macos_format():
    out = "1 packets transmitted, 1 packets received, 0.0% packet loss\nround-trip min/avg/max/stddev = 12.3/12.3/12.3/0.000 ms\n"
    assert MacPlatform().ping("x", lambda *a, **k: out) == (12.3, 0.0)


def test_notify_passes_text_as_argv_never_in_script(monkeypatch):
    got = {}
    monkeypatch.setattr(M.shutil, "which", lambda n: "/usr/bin/osascript")
    monkeypatch.setattr(M.subprocess, "Popen", lambda argv, **kw: got.update(argv=argv))
    evil = 'x" & (do shell script "rm -rf ~") & "'
    assert MacPlatform().notify(evil, '-e "tell"') is True
    argv = got["argv"]
    script = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
    assert script == M.NOTIFY_SCRIPT and not any(evil in l for l in script)       # the script text is constant
    assert argv[-2] == evil and argv[-1] == ' -e "tell"'                          # leading '-' defused
    monkeypatch.setattr(M.shutil, "which", lambda n: None)
    assert MacPlatform().notify("x") is False


class Settings:
    def __init__(self, tmp): self.root = tmp / "app"; self.logs_dir = tmp / "logs"; self.port = 8765


class FakeLaunchctl:
    def __init__(self): self.calls = []; self.loaded = False; self.running = False
    def __call__(self, argv, timeout=10):
        self.calls.append(argv[1:]); assert argv[0] == "launchctl"
        op = argv[1]
        if op == "print": return (0, "state = running\n" if self.running else "state = waiting\n") if self.loaded else (113, "Could not find service")
        if op == "bootstrap": self.loaded = self.running = True; return 0, ""
        if op == "bootout": self.loaded = self.running = False; return 0, ""
        return 0, ""


def test_launchagent_lifecycle(tmp_path):
    fl = FakeLaunchctl(); p = MacPlatform(home=tmp_path, uid=501, rc_run=fl)
    plist = tmp_path / "Library" / "LaunchAgents" / "io.github.tushar0905.laptopmonitor.plist"
    assert p.service_status()["installed"] is False
    assert p.service_install(Settings(tmp_path), "/venv/bin/python")["ok"]
    d = plistlib.loads(plist.read_bytes())
    assert d["Label"] == M.LABEL and d["ProgramArguments"] == ["/venv/bin/python", "-m", "ccc.cli", "serve"] and d["RunAtLoad"] is True
    assert d["EnvironmentVariables"]["PYTHONPATH"].endswith("app/backend")
    assert ["bootstrap", "gui/501", str(plist)] in fl.calls
    st = p.service_status(); assert st["installed"] and st["active"]
    assert p.service_install(Settings(tmp_path), "/venv/bin/python")["ok"] and ["bootout", f"gui/501/{M.LABEL}"] in fl.calls   # re-run = reload
    assert p.service_control("restart")["ok"] and ["kickstart", "-k", f"gui/501/{M.LABEL}"] in fl.calls
    assert p.service_control("stop")["ok"] and not fl.loaded
    assert p.service_control("start")["ok"] and fl.loaded
    assert p.service_uninstall()["ok"] and not plist.exists() and not fl.loaded
    assert p.service_control("start")["ok"] is False                      # nothing installed -> nothing to start


def test_plist_with_awkward_paths_is_valid_xml(tmp_path):
    s = Settings(tmp_path / "a&b <c>"); b = MacPlatform.plist_bytes(s, "/x/py thon")
    assert plistlib.loads(b)["WorkingDirectory"].endswith("app") and "a&amp;b" in b.decode()


def test_airport_24ghz_band_label():
    d = M.parse_airport_json(AIRPORT.replace("36 (5GHz, 80MHz)", "6 (2GHz, 20MHz)"), "en0")
    assert d["band"] == "2.4 GHz" and d["channel"] == 6 and d["width_mhz"] == 20


def test_bootstrap_retried_after_bootout_race(tmp_path):
    class Flaky(FakeLaunchctl):
        fails = 2
        def __call__(self, argv, timeout=10):
            if argv[1] == "bootstrap" and self.fails:
                self.fails -= 1; self.calls.append(argv[1:]); return 5, "Bootstrap failed: 5: Input/output error"
            return super().__call__(argv, timeout)
    fl = Flaky(); p = MacPlatform(home=tmp_path, uid=501, rc_run=fl); p.BOOTSTRAP_RETRY_S = 0
    assert p.service_install(Settings(tmp_path), "/venv/bin/python")["ok"] and fl.loaded
    assert sum(1 for c in fl.calls if c[0] == "bootstrap") == 3
    class Dead(FakeLaunchctl):
        def __call__(self, argv, timeout=10):
            if argv[1] == "bootstrap": self.calls.append(argv[1:]); return 5, "Bootstrap failed: 5: Input/output error"
            return super().__call__(argv, timeout)
    p = MacPlatform(home=tmp_path, uid=501, rc_run=Dead()); p.BOOTSTRAP_RETRY_S = 0
    r = p.service_install(Settings(tmp_path), "/venv/bin/python")
    assert not r["ok"] and "Input/output error" in r["detail"]
