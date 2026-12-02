"""Laptop monitoring tests. Hardware readers run against a SYNTHETIC fake /sys tree (tmp_path) or the real
read-only /proc via psutil. Nothing here writes outside tmp_path."""
import json, os, stat, sys, time
from pathlib import Path

import psutil
import pytest
from fastapi.testclient import TestClient

from ccc.alerts import AlertEngine, COOLDOWN_MS
from ccc.api import create_app
from ccc.db import connect, open_db
from ccc.platform.linux import LinuxPlatform as Hardware
from ccc.sysmon import (Agg, SystemMonitor, categorize, command_summary, redact_args, run_with_timeout, MIN, HOUR)
from conftest import LINUX_ONLY, assistant, write_lines

BASE = "http://127.0.0.1:8765"


pytestmark = LINUX_ONLY


def w(root: Path, rel: str, val: str):
    p = root / rel.lstrip("/"); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(val); return p


# ------------------------------------------------------------------ redaction & categories
@pytest.mark.parametrize("args,leak", [
    (["app", "--password=hunter2"], "hunter2"),
    (["app", "--api-key", "abc123secret"], "abc123secret"),
    (["app", "--token=xyz"], "xyz"),
    (["env", "GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123"], "ghp_abc"),
    (["curl", "https://user:pa55@example.com/x"], "pa55"),
    (["curl", "https://h/x?access_token=QQQ&b=1"], "QQQ"),
    (["node", "sk-ant-api03-AAAAAAAAAAAAAAAAAAAA"], "sk-ant-api03"),
    (["x", "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8"], "a1b2c3d4e5f6"),
    (["mysql", "-psecret", "--auth", "zzz"], "zzz"),
])
def test_redaction_removes_secrets(args, leak):
    out = " ".join(redact_args(args))
    assert leak not in out and "[redacted]" in out


def test_redaction_keeps_normal_args():
    a = ["/usr/bin/python3", "-m", "ccc.cli", "serve", "/srv/u/some/long/path/that/is/fine.py", "--port", "8765"]
    assert redact_args(a) == a
    s = command_summary(a)
    assert s.startswith("python3 -m ccc.cli serve")


def test_command_summary_truncates():
    assert len(command_summary(["x"] + ["arg"] * 200, 50)) == 50


@pytest.mark.parametrize("name,cmd,cat", [
    ("claude", ["claude", "--model", "opus"], "claude"),
    ("java", ["java", "-cp", "x", "org.gradle.launcher.daemon.bootstrap.GradleDaemon"], "gradle"),
    ("java", ["java", "-jar", "app.jar"], "java"),
    ("qemu-system-x86_64-headless", ["qemu-system-x86_64-headless", "-avd", "x"], "emulator"),
    ("chrome", ["/opt/google/chrome/chrome"], "browser"),
    ("firefox-esr", ["firefox-esr"], "browser"),
    ("dockerd", ["dockerd"], "docker"),
    ("python3", ["python3", "x.py"], "python"),
    ("bash", ["bash"], None),
])
def test_categorize(name, cmd, cat):
    assert categorize(name, cmd) == cat


def test_run_with_timeout_abandons_hung_call():
    ok, err = run_with_timeout(lambda: time.sleep(5), 0.2)
    assert not ok and isinstance(err, TimeoutError)
    ok, v = run_with_timeout(lambda: 42, 1)
    assert ok and v == 42


# ------------------------------------------------------------------ hardware readers (fake /sys)
def test_battery_charge_based_and_health(tmp_path):
    b = "/sys/class/power_supply/BAT1"
    for k, v in {"type": "Battery", "status": "Discharging", "capacity": "50", "charge_now": "2000000", "charge_full": "4000000",
                 "charge_full_design": "5000000", "voltage_now": "12000000", "current_now": "1000000", "cycle_count": "0"}.items():
        w(tmp_path, f"{b}/{k}", v)
    w(tmp_path, "/sys/class/power_supply/ADP1/type", "Mains"); w(tmp_path, "/sys/class/power_supply/ADP1/online", "0")
    w(tmp_path, "/sys/class/power_supply/hid-mouse/type", "Battery"); w(tmp_path, "/sys/class/power_supply/hid-mouse/scope", "Device")
    r = Hardware(str(tmp_path), nvidia_smi=None).battery()
    assert r["present"] and r["name"] == "BAT1" and r["percent"] == 50 and r["ac_online"] is False
    assert r["health_pct"] == 80.0
    assert r["power_w"] == 12.0
    assert r["seconds_remaining"] == 7200  # 2 Ah at 1 A
    assert r["cycle_count"] is None and "not supported" in r["cycle_count_note"]


def test_battery_energy_based_charging(tmp_path):
    b = "/sys/class/power_supply/BAT0"
    for k, v in {"type": "Battery", "status": "Charging", "capacity": "50", "energy_now": "30000000", "energy_full": "60000000",
                 "energy_full_design": "60000000", "power_now": "15000000"}.items():
        w(tmp_path, f"{b}/{k}", v)
    r = Hardware(str(tmp_path), nvidia_smi=None).battery()
    assert r["seconds_remaining"] == 7200 and r["capacity_unit"] == "Wh"


def test_no_battery(tmp_path):
    w(tmp_path, "/sys/class/power_supply/AC/type", "Mains"); w(tmp_path, "/sys/class/power_supply/AC/online", "1")
    assert Hardware(str(tmp_path), nvidia_smi=None).battery() == {"present": False, "ac_online": True}
    assert Hardware(str(tmp_path / "nothing"), nvidia_smi=None).battery() is None


def _gpu(tmp_path, slot, vendor, device, driver=None):
    d = tmp_path / "sys/bus/pci/devices" / slot
    w(tmp_path, f"/sys/bus/pci/devices/{slot}/class", "0x030200"); w(tmp_path, f"/sys/bus/pci/devices/{slot}/vendor", vendor)
    w(tmp_path, f"/sys/bus/pci/devices/{slot}/device", device)
    if driver:
        (tmp_path / "drivers" / driver).mkdir(parents=True, exist_ok=True)
        os.symlink(tmp_path / "drivers" / driver, d / "driver")
    return d


def test_nvidia_without_driver_is_unavailable_not_invented(tmp_path):
    _gpu(tmp_path, "0000:01:00.0", "0x10de", "0x1f99")
    g = Hardware(str(tmp_path), nvidia_smi=None).gpu()["devices"][0]
    assert g["vendor"] == "nvidia" and g["status"] == "unavailable" and "driver not loaded" in g["note"]
    assert all(g[k] is None for k in ("utilization", "vram_used", "vram_total", "temp_c", "power_w"))


def _fake_smi(tmp_path, body):
    p = tmp_path / "nvidia-smi"; p.write_text("#!/bin/sh\n" + body); p.chmod(0o755); return str(p)


def test_nvidia_smi_parsed(tmp_path):
    _gpu(tmp_path, "0000:01:00.0", "0x10de", "0x1f99", driver="nvidia")
    smi = _fake_smi(tmp_path, 'case "$1" in --query-gpu*) echo "Example GPU, 37, 10, 1024, 4096, 3072, 61, 12.5, 50.00, 1395, 2100, 4001, P0, [N/A]";; '
                              '*) echo "4242, 512";; esac\n')
    hw = Hardware(str(tmp_path)); hw.nvidia_smi = smi
    r = hw.gpu(); g = r["devices"][0]
    assert g["status"] == "ok" and g["utilization"] == 37 and g["vram_used"] == 1024 * 1048576 and g["temp_c"] == 61
    assert g["fan_pct"] is None  # [N/A] stays None
    assert r["processes"] == [{"pid": 4242, "gpu_mem": 512 * 1048576}]


def test_nvidia_smi_failure_backs_off(tmp_path):
    _gpu(tmp_path, "0000:01:00.0", "0x10de", "0x1f99", driver="nvidia")
    hw = Hardware(str(tmp_path)); hw.nvidia_smi = _fake_smi(tmp_path, "echo 'NVIDIA-SMI has failed'; exit 9\n")
    g = hw.gpu()["devices"][0]
    assert g["status"] == "unavailable" and "failed" in g["note"]
    assert hw._nv_fail_until > time.time() + 200  # no hammering a broken nvidia-smi


def test_intel_gpu_partial(tmp_path):
    d = _gpu(tmp_path, "0000:00:02.0", "0x8086", "0x3e9b", driver="i915")
    w(d, "drm/card0/gt_act_freq_mhz", "350"); w(d, "drm/card0/gt_max_freq_mhz", "1150")
    g = Hardware(str(tmp_path), nvidia_smi=None).gpu()["devices"][0]
    assert g["status"] == "partial" and g["clock_mhz"] == 350 and g["utilization"] is None


def test_throttle_and_block_devices(tmp_path):
    for c in ("cpu0", "cpu1"):
        w(tmp_path, f"/sys/devices/system/cpu/{c}/thermal_throttle/core_throttle_count", "5")
        w(tmp_path, f"/sys/devices/system/cpu/{c}/thermal_throttle/package_throttle_count", "7")
        w(tmp_path, f"/sys/devices/system/cpu/{c}/topology/physical_package_id", "0")
    assert Hardware(str(tmp_path), nvidia_smi=None).throttle() == {"core_events": 10, "package_events": 7, "core_time_ms": 0, "package_time_ms": 0}
    usb = tmp_path / "devices/pci/usb1/1-1/host/sdb"; usb.mkdir(parents=True)
    w(usb, "size", str(2 * 10 ** 9 // 512)); w(usb, "removable", "0"); (usb / "sdb1").mkdir(); w(usb, "sdb1/partition", "1")
    (tmp_path / "sys/block").mkdir(parents=True); os.symlink(usb, tmp_path / "sys/block/sdb")
    devs = Hardware(str(tmp_path), nvidia_smi=None).block_devices()
    assert devs[0]["name"] == "sdb" and devs[0]["removable"] and devs[0]["transport"] == "usb" and devs[0]["partitions"] == ["sdb1"]
    assert devs[0]["health"] is None and "not queried" in devs[0]["health_note"]


# ------------------------------------------------------------------ monitor on the real machine (read-only)
@pytest.fixture
def mon(env):
    open_db(env.settings.db_path).close()
    m = SystemMonitor(env.settings, lambda: connect(env.settings.db_path), hw=Hardware())
    m.info = m.hw.system_info()
    psutil.cpu_percent(percpu=True); psutil.cpu_times_percent()
    return m


def test_real_tick_cpu_ram_swap_net(mon):
    mon.tick(); time.sleep(0.6); mon.tick()
    s = mon.latest
    assert len(s["cpu"]["per_core"]) == psutil.cpu_count()
    assert 0 <= s["cpu"]["total"] <= 100 and all(0 <= x <= 100 for x in s["cpu"]["per_core"])
    m = s["mem"]
    assert m["used"] == m["total"] - m["available"] and m["available"] >= m["free"] - 1
    assert m["percent"] == pytest.approx(100 * m["used"] / m["total"], abs=0.01)
    assert m["swap_used"] <= m["swap_total"] or m["swap_total"] == 0
    assert s["net"]["rx_bps"] is not None and s["net"]["rx_bps"] >= 0
    assert any(i["name"] == "lo" for i in s["net"]["interfaces"])
    assert mon.info["threads"] == psutil.cpu_count()


def test_real_processes_sorted_and_detail(mon):
    mon.tick(); time.sleep(0.2); mon._read_procs(time.time())
    assert len(mon.procs) > 10
    cpu = [p["cpu"] or 0 for p in mon.top("cpu", 20)]; assert cpu == sorted(cpu, reverse=True)
    rss = [p["rss"] or 0 for p in mon.top("rss", 20)]; assert rss == sorted(rss, reverse=True)
    me = mon.process_detail(os.getpid())
    assert me and me["pid"] == os.getpid() and "pytest" in (me["command_full"] or "") and me["memory"]["rss"] > 0
    assert mon.process_detail(10 ** 9) is None


def test_storage_real_root_and_timeout_skip(mon, monkeypatch):
    mon._read_storage(time.time())
    root = next(m for m in mon.storage["mounts"] if m["mountpoint"] == "/")
    assert root["total"] > 0 and root["used"] + root["free"] <= root["total"]
    import ccc.sysmon as sm
    monkeypatch.setattr(sm, "run_with_timeout", lambda fn, t: (False, TimeoutError("timed out")))
    mon._read_storage(time.time() + 1)
    root = next(m for m in mon.storage["mounts"] if m["mountpoint"] == "/")
    assert root["status"] == "error" and root["total"] is None
    mon._read_storage(time.time() + 2)
    root = next(m for m in mon.storage["mounts"] if m["mountpoint"] == "/")
    assert root["status"] == "skipped"


def test_missing_temperatures_and_permission_errors(mon, monkeypatch):
    def boom(): raise PermissionError("denied")
    monkeypatch.setattr(psutil, "sensors_temperatures", boom)
    mon._read_temps()
    assert mon._temps["cpu"] is None and mon._temps["list"] == [] and mon._temps["cores"] == []
    mon.tick(); assert mon.latest["cpu"]["temp_c"] is None


# ------------------------------------------------------------------ aggregation / persistence
def test_agg_min_avg_max_ignores_none():
    a = Agg(); a.add({"cpu": 10, "t": None}); a.add({"cpu": 30}); a.add({"cpu": 20, "gpu": None})
    assert a.result() == {"cpu": [10, 20, 30]}


def test_minute_flush_hourly_rollup_retention_history(mon):
    base = (int(time.time() * 1000) // HOUR - 3) * HOUR
    c = connect(mon.s.db_path)
    for i in range(120):  # two synthetic hours
        c.execute("INSERT INTO sys_minute VALUES(?,?,?)", (base + i * MIN, 60, json.dumps({"cpu": [i % 60, 50, 50 + i % 60]})))
    c.execute("INSERT INTO sys_minute VALUES(?,?,?)", (base - 40 * 86_400_000, 60, json.dumps({"cpu": [1, 1, 1]})))  # old
    mon.rollup_hours()
    rows = c.execute("SELECT ts_ms, n, metrics_json FROM sys_hourly WHERE ts_ms>=? ORDER BY ts_ms", (base,)).fetchall()
    assert [r[0] for r in rows] == [base, base + HOUR] and rows[0][1] == 3600
    assert json.loads(rows[0][2])["cpu"] == [0, 50.0, 109]
    mon.rollup_hours()  # idempotent
    assert c.execute("SELECT COUNT(*) FROM sys_hourly WHERE ts_ms>=?", (base,)).fetchone()[0] == 2
    mon._maintenance()
    assert c.execute("SELECT COUNT(*) FROM sys_minute WHERE ts_ms<?", (base - 30 * 86_400_000,)).fetchone()[0] == 0
    h = mon.history(base, base + 2 * HOUR - 1, ["cpu"])
    assert h["source"] == "sys_minute" and h["stats"]["cpu"]["max"] == 109 and h["stats"]["cpu"]["avg"] == 50
    assert len(h["series"]) <= 400
    rows = mon.export_rows(base, base + 2 * HOUR)
    assert len(rows) == 120 and {"cpu_min", "cpu_avg", "cpu_max"} <= rows[0].keys()


def test_live_minute_flush_writes_aggregate_and_procs(mon):
    t = time.time()
    mon.tick(t); mon._read_procs(t)
    mon._proc_minute[1] = {"name": "synthetic", "category": None, "cpu_sum": 90, "n": 3, "cpu_max": 40, "rss_max": 10, "gpu_mem": None}
    mon._flush_minute()
    c = connect(mon.s.db_path)
    r = c.execute("SELECT n, metrics_json FROM sys_minute").fetchone()
    assert r[0] == 1 and "cpu" in json.loads(r[1])
    assert c.execute("SELECT cpu_avg FROM proc_minute WHERE name='synthetic'").fetchone()[0] == 30
    assert mon.process_history("synthetic", 1)["series"]


def test_ring_history_for_short_ranges(mon):
    mon.tick(); time.sleep(0.2); mon.tick()
    now = int(time.time() * 1000)
    h = mon.history(now - 60_000, now, ["cpu", "mem_pct"])
    assert h["source"] == "ring_1s" and len(h["series"]) == 2 and h["stats"]["mem_pct"]["avg"] is not None


def test_stale_detection(mon):
    assert mon.status()["stale"] is True  # never sampled
    mon.tick(); assert mon.status()["stale"] is False
    mon.health["last_sample_at"] -= 10_000
    assert mon.status()["stale"] is True


# ------------------------------------------------------------------ system alerts
class FakeMon:
    interval = 1.0
    def __init__(self): self.vals = {}; self.storage = {"mounts": []}; self.battery = None
    def window_avg(self, metric, seconds):
        v = self.vals.get(metric); return (v, seconds) if v is not None else (None, 0)


def test_system_alerts_dedupe_resolve_cooldown(env):
    conn = open_db(env.settings.db_path)
    eng = AlertEngine(env.settings, conn)
    m = FakeMon(); now = 10 ** 12
    m.vals["cpu"] = 97
    assert eng.evaluate_system(m, now) == 1
    assert eng.evaluate_system(m, now + 15_000) == 0            # same episode: no duplicate
    m.vals["cpu"] = 20
    eng.evaluate_system(m, now + 30_000)
    assert conn.execute("SELECT status FROM alerts WHERE rule='cpu_high'").fetchone()[0] == "resolved"
    m.vals["cpu"] = 99
    assert eng.evaluate_system(m, now + 60_000) == 0            # cooldown
    assert eng.evaluate_system(m, now + COOLDOWN_MS + 1) == 1   # new episode after cooldown
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE rule='cpu_high'").fetchone()[0] == 2


def test_system_alerts_storage_swap_temp_battery_and_disabled(env):
    conn = open_db(env.settings.db_path); eng = AlertEngine(env.settings, conn); m = FakeMon()
    m.storage = {"mounts": [{"mountpoint": "/", "percent": 96, "free": 4e9, "loop": False},
                            {"mountpoint": "/data", "percent": 40, "free": 1e11, "loop": False},
                            {"mountpoint": "/var/lib/docker", "percent": 99, "free": 1, "loop": True}]}
    m.vals.update(swap_pct=99, cpu_temp=97, mem_pct=50)
    m.battery = {"present": True, "percent": 9, "status": "Discharging"}
    eng.evaluate_system(m, 10 ** 12)
    rules = {r[0]: r[1] for r in conn.execute("SELECT rule, severity FROM alerts")}
    assert rules == {"storage_high": "critical", "swap_high": "warning", "cpu_temp_high": "critical", "battery_low": "warning"}
    conn.execute("UPDATE alert_rules SET enabled=0 WHERE rule='swap_high'")
    conn.execute("DELETE FROM alerts")
    eng.evaluate_system(m, 10 ** 12 + COOLDOWN_MS * 2)
    assert "swap_high" not in {r[0] for r in conn.execute("SELECT rule FROM alerts")}


def test_short_window_does_not_fire(env):
    conn = open_db(env.settings.db_path); eng = AlertEngine(env.settings, conn)
    class Few(FakeMon):
        def window_avg(self, metric, seconds): return (100.0, 3) if metric == "cpu" else (None, 0)
    assert eng.evaluate_system(Few(), 10 ** 12) == 0


def test_ingest_stalled_alert(env):
    conn = open_db(env.settings.db_path); eng = AlertEngine(env.settings, conn)
    eng.evaluate_system(FakeMon(), 10 ** 12, ingest_state=lambda: (True, "file watcher is not running"))
    assert conn.execute("SELECT title FROM alerts WHERE rule='ingest_stalled'").fetchone()[0].endswith("file watcher is not running")


# ------------------------------------------------------------------ API
@pytest.fixture
def client(env):
    write_lines(env.file("a.jsonl"), [
        assistant("c1", model="claude-opus-5-5", inp=100, out=10, ts="2026-11-20T10:00:00.000Z"),
        assistant("f1", model="claude-fable-5-2", inp=40, out=4, ts="2026-11-20T10:05:00.000Z"),
        assistant("f2", model="claude-fable-5-2", inp=60, out=6, ts="2026-11-20T10:06:00.000Z"),
    ])
    app = create_app(env.settings, start_services=False)
    c = TestClient(app, base_url=BASE); c.svc = app.state.svc
    c.svc.ing.scan()
    m = c.svc.sysmon; m.info = m.hw.system_info()
    m.tick(); time.sleep(0.2); m.tick(); m._read_procs(time.time())
    return c


def test_api_system_endpoints(client):
    s = client.get("/api/system").json()
    assert s["latest"]["cpu"]["total"] is not None and s["info"]["threads"] and s["health"]["stale"] is False
    assert client.get("/api/system/series?seconds=60").json()["points"]
    assert client.get("/api/system/series?seconds=0").status_code == 400
    p = client.get("/api/system/processes?sort=rss&limit=5").json()
    assert len(p["processes"]) == 5 and p["total"] > 5
    rss = [x["rss"] or 0 for x in p["processes"]]; assert rss == sorted(rss, reverse=True)
    me = client.get(f"/api/system/processes?q={os.getpid()}").json()
    assert me["matched"] >= 1
    assert client.get(f"/api/system/processes/{os.getpid()}").status_code == 200
    assert client.get("/api/system/processes/999999999").status_code == 404
    assert client.get("/api/system/processes?sort=bogus").status_code == 400
    assert client.get("/api/system/history?metrics=cpu,nope").status_code == 400
    h = client.get("/api/system/history?metrics=cpu,mem_pct&from=%d" % (int(time.time() * 1000) - 60_000)).json()
    assert h["source"] == "ring_1s"
    assert client.get("/api/system/export?format=csv").status_code == 200
    assert client.get("/api/system/storage-history").status_code == 200
    health = client.get("/api/health").json()
    assert any(s["id"] == "system" for s in health["sources"]) and "system" in health


def test_api_no_kill_endpoints(client):
    for method in ("post", "delete", "put"):
        r = getattr(client, method)(f"/api/system/processes/{os.getpid()}", headers={"X-CCC-Token": client.svc.s.token_path.read_text()})
        assert r.status_code in (403, 404, 405)
    assert psutil.pid_exists(os.getpid())


def test_api_provider_split_and_filter(client):
    r = client.get("/api/providers?from=2026-11-01&to=2026-11-30").json()
    assert r["providers"]["fable"]["totals"]["input"] == 100 and r["providers"]["fable"]["models"] == ["claude-fable-5-2"]
    assert r["providers"]["claude"]["totals"]["input"] == 100 and r["providers"]["claude"]["totals"]["requests"] == 1
    o = client.get("/api/overview?from=2026-11-01&to=2026-11-30&provider=fable").json()
    assert o["totals"]["requests"] == 2
    o = client.get("/api/overview?from=2026-11-01&to=2026-11-30&provider=claude&models=claude-fable-5-2").json()
    assert o["totals"]["requests"] == 0  # a fable model can never leak into the Claude view
    assert client.get("/api/overview?provider=x").status_code == 400


def test_provider_filter_on_models_projects_analytics(client):
    R = "from=2026-11-01&to=2026-11-30"
    ms = client.get(f"/api/models?{R}&provider=fable").json()
    assert [m["model"] for m in ms] == ["claude-fable-5-2"]
    assert all("fable" not in m["model"] for m in client.get(f"/api/models?{R}&provider=claude").json())
    pr = client.get(f"/api/projects?{R}&provider=fable").json()
    assert sum(p.get("requests", p.get("totals", {}).get("requests", 0)) for p in pr) == 2
    an_f = client.get(f"/api/analytics?{R}&provider=fable").json(); an_a = client.get(f"/api/analytics?{R}").json()
    assert an_f != an_a


@pytest.mark.parametrize("args,leak", [
    (["mysql", "-pS3cretPw", "db"], "S3cretPw"),
    (["sshpass", "-p", "hunter2", "ssh", "h"], "hunter2"),
    (["curl", "-u", "bob:pa55w0rd", "https://x"], "pa55w0rd"),
    (["curl", "-H", "Authorization: Bearer shorttok123", "https://x"], "shorttok123"),
    (["curl", "-H", "X-Api-Key: abc", "https://x"], "abc"),
    (["app", "--password", "-dashstart"], "-dashstart"),
    (["env", "OPENAI_KEY=zzz111"], "zzz111"),
    (["python", "-c", '{"token": "tok999"}'], "tok999"),
])
def test_redaction_hardened(args, leak):
    out = " ".join(redact_args(args))
    assert leak not in out and "[redacted]" in out


def test_redaction_keeps_paths_and_ports():
    a = ["/usr/lib/jvm/java-25-openjdk-amd64/bin/java", "-cp", "/srv/u/.gradle/wrapper/dists/gradle-8.10-bin/abcdef0123456789abcdef0123456789/lib/x.jar", "-p", "8080"]
    out = redact_args(a)
    assert out[0] == a[0] and out[-1] == "8080"


def test_limit_hit_one_alert_per_window_and_resolves(env):
    conn = open_db(env.settings.db_path); eng = AlertEngine(env.settings, conn)
    now = 10 ** 12; resets = (now + 3_600_000) // 1000
    for i in range(5):
        conn.execute("INSERT INTO limit_events(event_key, ts_ms, limit_type, status, resets_at) VALUES(?,?,?,?,?)",
                     (f"k{i}", now - 1000 * i, "five_hour", "rejected", resets))
    eng.evaluate(now)
    rows = conn.execute("SELECT status FROM alerts WHERE rule='limit_hit'").fetchall()
    assert len(rows) == 1 and rows[0][0] == "active"
    eng.evaluate(resets * 1000 + 1)
    assert conn.execute("SELECT status FROM alerts WHERE rule='limit_hit'").fetchone()[0] == "resolved"


def test_thermal_extras_fake_sysfs(tmp_path):
    w(tmp_path, "/sys/class/thermal/thermal_zone0/type", "acpitz"); w(tmp_path, "/sys/class/thermal/thermal_zone0/temp", "97000")
    w(tmp_path, "/sys/class/thermal/thermal_zone0/trip_point_0_temp", "100000"); w(tmp_path, "/sys/class/thermal/thermal_zone0/trip_point_0_type", "critical")
    w(tmp_path, "/sys/class/thermal/thermal_zone0/trip_point_1_temp", "-274000"); w(tmp_path, "/sys/class/thermal/thermal_zone0/trip_point_1_type", "passive")
    for i, cur in enumerate(("0", "2")):
        w(tmp_path, f"/sys/class/thermal/cooling_device{i}/type", "Processor"); w(tmp_path, f"/sys/class/thermal/cooling_device{i}/cur_state", cur)
        w(tmp_path, f"/sys/class/thermal/cooling_device{i}/max_state", "3")
    w(tmp_path, "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", "powersave")
    w(tmp_path, "/sys/devices/system/cpu/intel_pstate/no_turbo", "1")
    x = Hardware(str(tmp_path), nvidia_smi=None).thermal_extras()
    assert x["zones"] == [{"name": "acpitz", "temp_c": 97.0, "trips": [{"type": "critical", "temp_c": 100.0}], "policy": None}]
    assert x["cooling"] == [{"type": "Processor", "devices": 2, "active": 1, "max_state": 3, "max_cur_state": 2}]
    assert x["policy"]["governor"] == "powersave" and x["policy"]["turbo"] is False
    assert x["fans"] == [] and "not exposed" in x["fans_note"]
    assert x["package_power_w"] is None


def test_throttle_time_pct(mon, monkeypatch):
    seq = iter([{"core_events": 0, "package_events": 0, "core_time_ms": 0, "package_time_ms": 0},
                {"core_events": 50, "package_events": 20, "core_time_ms": 3000, "package_time_ms": 12000}])
    monkeypatch.setattr(mon.hw, "throttle", lambda: next(seq))
    t = time.time(); mon.tick(t); mon.tick(t + 30)
    th = mon.latest["thermal"]["throttle"]
    assert th["package_time_pct"] == 40.0 and th["core_time_pct"] == 10.0 and th["throttling"]
    assert mon._compact(mon.latest)["throttle_pct"] == 40.0


def test_throttling_alert(env):
    conn = open_db(env.settings.db_path); eng = AlertEngine(env.settings, conn); m = FakeMon()
    m.vals["throttle_pct"] = 43
    eng.evaluate_system(m, 10 ** 12)
    assert conn.execute("SELECT title FROM alerts WHERE rule='cpu_throttling'").fetchone()[0].startswith("CPU thermally throttled 43%")


def test_bunched_ticks_carry_rates_forward(mon):
    mon.tick(); time.sleep(0.6); mon.tick()
    rx = mon.latest["net"]["rx_bps"]; assert rx is not None
    mon.tick()  # immediately again: interval < 0.5 s
    assert mon.latest["net"]["rx_bps"] == rx and mon.latest["disk_io"]["read_bps"] is not None
