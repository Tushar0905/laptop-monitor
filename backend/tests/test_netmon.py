"""Network monitor: parsers, data-usage accounting across restarts/reboots, per-app deltas, LAN device tracking.
All inputs are SYNTHETIC; no real network is touched (sweep disabled, commands faked)."""
import struct, time
from collections import namedtuple

from fastapi.testclient import TestClient

from ccc import netmon
from ccc.api import create_app
from ccc.db import open_db, connect
from conftest import Env, link_device

C = namedtuple("C", "bytes_recv bytes_sent")

IW = """Connected to 00:00:5e:00:00:3f (on wlan0)
\tSSID: ExampleNet_5G
\tfreq: 5300.0
\tRX: 323145197 bytes (553553 packets)
\tsignal: -46 dBm
\trx bitrate: 780.0 MBit/s VHT-MCS 4 160MHz short GI VHT-NSS 2
\ttx bitrate: 866.7 MBit/s VHT-MCS 9 160MHz short GI VHT-NSS 1
"""

PING_OK = """--- 10.20.30.1 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 402ms
rtt min/avg/max/mdev = 1.912/2.505/3.101/0.485 ms
"""
PING_LOSS = "--- 1.1.1.1 ping statistics ---\n3 packets transmitted, 0 received, 100% packet loss, time 2050ms\n"

SS1 = """0      0      10.20.30.18:40000     142.250.1.1:443   users:(("chrome",pid=10,fd=3))
\t cubic bytes_sent:500 bytes_acked:400 bytes_received:1000 segs_out:2
0      0      127.0.0.1:8765     127.0.0.1:45534   users:(("python3",pid=11,fd=33))
\t cubic bytes_acked:99999 bytes_received:99999
0      0      10.20.30.18:40001     20.1.1.1:443
\t cubic bytes_acked:10 bytes_received:20
"""
SS2 = """0      0      10.20.30.18:40000     142.250.1.1:443   users:(("chrome",pid=10,fd=3))
\t cubic bytes_acked:1400 bytes_received:6000
0      0      10.20.30.18:40002     151.101.1.1:443   users:(("code",pid=12,fd=9))
\t cubic bytes_acked:50 bytes_received:300
0      0      10.20.30.18:40001     20.1.1.1:443
\t cubic bytes_acked:10 bytes_received:20
"""

NEIGH = """10.20.30.1 lladdr 00:00:5e:00:00:05 REACHABLE
10.20.30.8 lladdr da:00:5e:00:00:94 REACHABLE
10.20.30.9 lladdr 10:96:93:00:00:2f STALE
10.20.30.50 FAILED
10.20.30.51 INCOMPLETE
"""


def test_parse_iw_link():
    d = netmon.parse_iw_link(IW)
    assert d["connected"] and d["ssid"] == "ExampleNet_5G" and d["band"] == "5 GHz" and d["channel"] == 60
    assert d["signal_dbm"] == -46 and d["quality_pct"] == 100 and d["rx_mbps"] == 780.0 and d["tx_mbps"] == 866.7
    assert d["width_mhz"] == 160 and d["standard"] == "Wi-Fi 5"
    assert netmon.parse_iw_link("Not connected.") == {"connected": False}
    two = netmon.parse_iw_link("Connected to aa:bb:cc:dd:ee:ff (on wlan0)\n\tfreq: 2437\n\tsignal: -80 dBm\n\trx bitrate: 72.2 MBit/s MCS 7 short GI\n")
    assert two["band"] == "2.4 GHz" and two["channel"] == 6 and two["quality_pct"] == 40 and two["standard"] == "Wi-Fi 4"


def test_parse_ping():
    assert netmon.parse_ping(PING_OK) == (2.505, 0.0)
    assert netmon.parse_ping(PING_LOSS) == (None, 100.0)
    assert netmon.parse_ping("") == (None, None)


def test_parse_ss_skips_loopback_and_names_unknown_owner():
    d = netmon.parse_ss(SS1)
    assert len(d) == 2
    assert d[("10.20.30.18:40000", "142.250.1.1:443", 10)] == ("chrome", 1000, 400)
    assert d[("10.20.30.18:40001", "20.1.1.1:443", 0)] == ("other users", 20, 10)


def test_parse_neigh_only_answering_devices():
    assert netmon.parse_neigh(NEIGH) == [("10.20.30.1", "00:00:5e:00:00:05"), ("10.20.30.8", "da:00:5e:00:00:94")]


def test_private_mac_and_vendor(tmp_path):
    assert netmon.private_mac("da:00:5e:00:00:94") and not netmon.private_mac("10:96:93:00:00:2f")
    oui = tmp_path / "oui.txt"; oui.write_text("109693 Amazon Technologies\nE4AEE4 Tuya Smart\n")
    netmon._oui_cache.clear()
    assert netmon.vendor_for("10:96:93:00:00:2f", files=(str(oui),)) == "Amazon Technologies"
    assert netmon.vendor_for("da:00:5e:00:00:94", files=(str(oui),)) is None     # private: no vendor
    assert netmon.vendor_for("00:00:00:00:00:01", files=(str(oui),)) is None
    netmon._oui_cache.clear()


def test_parse_mdns_ptr():
    # answer to 8.1.168.192.in-addr.arpa PTR -> Android_56PYZPXY.local (compression pointer to the question name)
    q = b"".join(bytes([len(p)]) + p.encode() for p in "8.1.168.192.in-addr.arpa".split(".")) + b"\0"
    target = b"\x10Android_56PYZPXY\x05local\x00"
    pkt = struct.pack(">HHHHHH", 0, 0x8400, 0, 1, 0, 0) + q + struct.pack(">HHIH", 12, 0x8001, 120, len(target)) + target
    assert netmon.parse_mdns_ptr(pkt) == "Android_56PYZPXY"
    assert netmon.parse_mdns_ptr(b"\x00" * 5) is None


def mon(tmp_path, counters=None, runner=None, boot=1000):
    db = tmp_path / "n.sqlite3"; open_db(db).close()
    state = {"c": counters or {}, "boot": boot}
    m = netmon.NetMonitor(lambda: connect(db), None, runner=runner or (lambda argv, t=10: ""),
                          counters=lambda: state["c"], boot_time=lambda: state["boot"], mdns=None, sweep=False)
    return m, state, db


def test_usage_accounting_survives_restart_and_reboot(tmp_path):
    now = time.time()
    m, st, db = mon(tmp_path, {"wlan0": C(1000, 500), "lo": C(9e9, 9e9), "docker0": C(5, 5)})
    m.account(now)                                  # first ever sample: baseline only
    assert m.usage(now)["today"] == {"rx": 0, "tx": 0}
    st["c"] = {"wlan0": C(4000, 1500)}
    m.account(now)
    assert m.usage(now)["today"] == {"rx": 3000, "tx": 1000}
    # service restart (new object, same boot): picks up from the stored counters, nothing lost or double counted
    m2 = netmon.NetMonitor(lambda: connect(db), None, counters=lambda: {"wlan0": C(5000, 1600)}, boot_time=lambda: 1002, mdns=None, sweep=False)
    m2.account(now)
    assert m2.usage(now)["today"] == {"rx": 4000, "tx": 1100}
    # reboot: counters restart from 0, everything since boot is new traffic
    m3 = netmon.NetMonitor(lambda: connect(db), None, counters=lambda: {"wlan0": C(700, 300)}, boot_time=lambda: 99999, mdns=None, sweep=False)
    m3.account(now)
    u = m3.usage(now)
    assert u["today"] == {"rx": 4700, "tx": 1400} and u["month"]["rx"] == 4700
    assert len(u["days"]) == 30 and u["days"][-1]["rx"] == 4700 and u["hours"][-1]["rx"] == 4700
    assert [i["iface"] for i in u["interfaces"]] == ["wlan0"]


def test_app_usage_deltas(tmp_path, monkeypatch):
    out = {"ss": SS1}
    def runner(argv, t=10): return out["ss"] if "ss" in argv[0] else ""
    m, _, _ = mon(tmp_path, runner=runner)
    monkeypatch.setattr(netmon, "which", lambda cmd: "/usr/bin/ss" if cmd == "ss" else None)
    now = time.time()
    m.sample_apps(now)                              # baseline: existing connections' history is not counted
    assert m.apps(now) == []
    m._ss_t -= 10
    out["ss"] = SS2
    m.sample_apps(now)
    a = {x["name"]: x for x in m.apps(now)}
    assert a["chrome"]["rx"] == 5000 and a["chrome"]["tx"] == 1000 and abs(a["chrome"]["rx_bps"] - 500) < 50
    assert a["code"]["rx"] == 300                   # a new connection counts in full
    assert "other users" not in a                   # unchanged counters
    assert list(a) == ["chrome", "code"]


def test_lan_devices_online_and_first_seen(tmp_path, monkeypatch):
    def runner(argv, t=10):
        if argv[:3] == ["ip", "-4", "route"]: return "default via 10.20.30.1 dev wlan0 proto dhcp\n"
        if argv[:3] == ["ip", "-4", "neigh"]: return NEIGH
        return ""
    m, _, _ = mon(tmp_path, runner=runner)
    import socket
    A = namedtuple("A", "family address netmask")
    monkeypatch.setattr(netmon.psutil, "net_if_addrs", lambda: {"wlan0": [A(socket.AF_INET, "10.20.30.18", "255.255.255.0"),
                                                                          A(netmon.psutil.AF_LINK, "AA:00:00:00:00:18", None)]})
    t = time.time()
    m.scan_lan(t)
    d = m.devices(t)
    assert d["online"] == 3 and d["subnet"] == "10.20.30.0/24"
    me = next(x for x in d["list"] if x["is_self"]); gw = next(x for x in d["list"] if x["is_gateway"])
    assert me["ip"] == "10.20.30.18" and gw["mac"] == "00:00:5e:00:00:05" and d["list"][0]["is_self"]
    phone = next(x for x in d["list"] if x["mac"] == "da:00:5e:00:00:94")
    assert phone["private_mac"] and phone["online"]
    # next scans: the phone is gone; it stays "online" for one missed scan, then goes offline; first_seen kept
    NEIGH2 = "10.20.30.1 lladdr 00:00:5e:00:00:05 REACHABLE\n"
    m.run = lambda argv, t_=10: NEIGH2 if argv[:3] == ["ip", "-4", "neigh"] else runner(argv)
    m.scan_lan(t + 300); assert next(x for x in m.devices(t + 300)["list"] if x["mac"] == phone["mac"])["online"]
    m.scan_lan(t + 700)
    p2 = next(x for x in m.devices(t + 700)["list"] if x["mac"] == phone["mac"])
    assert not p2["online"] and p2["first_seen"] == phone["first_seen"] and p2["last_seen"] == phone["last_seen"]
    b = m.brief(t + 700)
    assert b["online"] == 2 and {x["mac"] for x in b["devices"]} >= {phone["mac"]}


def test_network_endpoint_shape_and_remote_read(tmp_path):
    env = Env(tmp_path, remote_hosts=["laptop.example.ts.net"])
    c = TestClient(create_app(env.settings, start_services=False), base_url="http://127.0.0.1:8765")
    d = c.get("/api/network?days=7").json()
    assert {"server_time", "wifi", "quality", "live", "usage", "apps", "devices", "notes"} <= d.keys()
    assert d["apps"]["days"] == 7 and len(d["usage"]["days"]) == 30
    assert c.get("/api/network?days=x").json()["apps"]["days"] == 1
    assert "lan" in c.get("/api/mobile").json()
    hdr = {"host": "laptop.example.ts.net", "tailscale-user-login": "someone@example.com"}
    assert c.get("/api/network", headers=hdr).status_code == 401      # remote reads need a device token
    r = c.get("/api/network", headers={**hdr, "Authorization": "Bearer " + link_device(env.settings)})
    assert r.status_code == 200


# ------------------------------------------------------------------ data cap / billing cycle
def test_cycle_bounds_billing_day():
    t = time.mktime((2026, 11, 30, 23, 0, 0, 0, 0, -1))
    s, e = netmon.cycle_bounds(t, 1)
    assert time.localtime(s / 1000)[:3] == (2026, 11, 1) and time.localtime(e / 1000)[:3] == (2026, 12, 1)
    s, e = netmon.cycle_bounds(time.mktime((2026, 1, 3, 9, 0, 0, 0, 0, -1)), 5)
    assert time.localtime(s / 1000)[:3] == (2025, 12, 5) and time.localtime(e / 1000)[:3] == (2026, 1, 5)
    s, e = netmon.cycle_bounds(time.mktime((2026, 12, 20, 9, 0, 0, 0, 0, -1)), 15)
    assert time.localtime(s / 1000)[:3] == (2026, 12, 15) and time.localtime(e / 1000)[:3] == (2027, 1, 15)


def test_owner_label_for_other_users_sockets():
    line = '0 0 1.2.3.4:5 6.7.8.9:443 timer:(on,1ms,0) uid:0 ino:1 sk:2 cgroup:/system.slice/docker.service <->'
    assert netmon.owner_label(line) == "docker (root)"
    assert netmon.owner_label("x uid:0 cgroup:/system.slice/docker-0123456789abcdef0123.scope") == "Docker container (root)"
    assert netmon.owner_label("x uid:0") == "user root"
    assert netmon.owner_label("x") == "other users"
    ss = ('0 0 10.20.30.18:1 54.85.1.1:443 uid:0 ino:1 cgroup:/system.slice/example_metrics.service <->\n'
          '\t cubic bytes_acked:5 bytes_received:9\n')
    assert list(netmon.parse_ss(ss).values()) == [("example_metrics (root)", 9, 5)]


class S:
    data_cap_gb = 3000; data_alert_gb = 2500; billing_day = 1; desktop_notifications = False


class FakeAlerts:
    def __init__(self): self.keys = set(); self.made = []
    def _create(self, rule, sev, title, detail, key):
        if key in self.keys: return False
        self.keys.add(key); self.made.append((rule, sev, title)); return True


def test_cycle_counts_backfill_and_alerts_once(tmp_path):
    G = netmon.GB
    db = tmp_path / "c.sqlite3"; open_db(db).close()
    now = time.mktime((2026, 11, 15, 12, 30, 0, 0, 0, -1))
    cnt = {"c": {"wlan0": C(1000 * G, 40 * G), "docker0": C(3 * G, 2 * G)}}
    alerts, notes = FakeAlerts(), []
    m = netmon.NetMonitor(lambda: connect(db), None, counters=lambda: cnt["c"], boot_time=lambda: int(now - 3600), mdns=None, sweep=False,
                          settings=S(), alerts=alerts, notify=lambda t, s: notes.append((t, s)))
    m.account(now)                                   # first sight: since-boot traffic becomes backfill
    cy = m.cycle(now)
    assert cy["before_tracking"]["bytes"] == 1040 * G and cy["used_gb"] == 1040.0
    assert cy["containers"] == {"rx": 2 * G, "tx": 3 * G} and m.usage(now)["today"] == {"rx": 0, "tx": 0}
    m.check_cap(now); assert alerts.made == [] and notes == []
    cnt["c"] = {"wlan0": C(2790 * G, 50 * G), "docker0": C(500 * G, 2 * G)}   # +1790 rx, +10 tx; docker not counted
    m.account(now)
    cy = m.cycle(now)
    assert cy["used_gb"] == 2840.0 and cy["laptop"]["rx"] == 2790 * G
    m.check_cap(now); m.check_cap(now)
    assert [a[1] for a in alerts.made] == ["warning"] and len(notes) == 1 and "2,840 GB of 3,000 GB" in notes[0][0]
    cnt["c"] = {"wlan0": C(3400 * G, 50 * G)}
    m.account(now); m.check_cap(now)
    assert [a[1] for a in alerts.made] == ["warning", "critical"] and len(notes) == 2
    assert m.brief(now)["cycle"]["used_gb"] == 3450.0


def test_backfill_rebuilt_for_existing_tracking(tmp_path):
    G = netmon.GB
    db = tmp_path / "b.sqlite3"; c = open_db(db)
    now = time.mktime((2026, 11, 15, 12, 30, 0, 0, 0, -1)); boot = int(now - 86400)   # mid-cycle: the test must not depend on today's date
    c.execute("INSERT INTO net_counter_state VALUES('wlan0',?,?,?)", (boot, 1200 * G, 45 * G))
    c.execute("INSERT INTO net_usage_hourly VALUES(?,?,?,?)", (netmon.local_hour_ms(now), "wlan0", 5 * G, 3 * G))
    c.close()
    m = netmon.NetMonitor(lambda: connect(db), None, counters=lambda: {"wlan0": C(1200 * G, 45 * G)}, boot_time=lambda: boot,
                          mdns=None, sweep=False, settings=S())
    m.account(now)
    cy = m.cycle(now)
    assert cy["before_tracking"]["bytes"] == (1195 + 42) * G and cy["used_gb"] == 1245.0
