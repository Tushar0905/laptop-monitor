"""`remote on|off|status` against a FAKE tailscale executable on PATH (never the real tailnet)."""
import json, os, stat, time
import pytest
from ccc import cli, remote
from conftest import POSIX_ONLY
from ccc.config import load_settings

pytestmark = POSIX_ONLY


FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
log = os.environ["FAKE_TS_LOG"]; mode = os.environ.get("FAKE_TS_MODE", "ok")
open(log, "a").write(json.dumps(sys.argv[1:]) + "\n")
a = sys.argv[1:]
if a[:1] == ["status"]:
    state = "NeedsLogin" if mode == "loggedout" else "Running"
    print(json.dumps({"BackendState": state, "Self": {"DNSName": "fakebox.tail1234.ts.net."}})); sys.exit(0)
if a[:1] == ["serve"] and ("reset" in a or "off" in a): sys.exit(0)
if a[:1] == ["serve"] and "status" in a: print("https://fakebox.tail1234.ts.net (tailnet only)"); sys.exit(0)
if a[:1] == ["serve"]:
    https = any(x.startswith("--https") for x in a)
    if https and mode == "hang": time.sleep(120)
    if https and mode in ("nocert",): print("HTTPS not enabled", file=sys.stderr); sys.exit(1)
    if mode == "allfail": sys.exit(1)
    sys.exit(0)
sys.exit(2)
'''


@pytest.fixture
def ts(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"; bin_.mkdir()
    exe = bin_ / "tailscale"; exe.write_text(FAKE); exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "ts.log"
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_TS_LOG", str(log))
    monkeypatch.setattr(remote, "SERVE_TIMEOUT_S", 1.5)
    s = load_settings()
    s.port = 8765
    def calls(): return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    return s, calls, monkeypatch


def test_https_path_sets_hosts_and_url(ts):
    s, calls, _ = ts
    r = remote.remote_on(s)
    assert r["scheme"] == "https" and r["url"] == "https://fakebox.tail1234.ts.net" and r["note"] is None
    serve = [c for c in calls() if c[0] == "serve"]
    assert serve == [["serve", "--bg", "--yes", "--https=443", "http://127.0.0.1:8765"]]       # never funnel
    saved = json.loads(s.config_path.read_text())
    assert saved["remote_hosts"] == ["fakebox.tail1234.ts.net"] and saved["remote_url"] == "https://fakebox.tail1234.ts.net"
    assert not any("funnel" in " ".join(c) for c in calls())


def test_https_failure_falls_back_to_http(ts):
    s, calls, mp = ts
    mp.setenv("FAKE_TS_MODE", "nocert")
    r = remote.remote_on(s)
    assert r["scheme"] == "http" and r["url"] == "http://fakebox.tail1234.ts.net" and "HTTP inside the tailnet" in r["note"]
    assert [c[3] for c in calls() if c[0] == "serve"] == ["--https=443", "--http=80"]


def test_hanging_https_serve_is_killed_after_timeout_then_http(ts):
    s, calls, mp = ts
    mp.setenv("FAKE_TS_MODE", "hang")
    t = time.time()
    r = remote.remote_on(s)
    assert time.time() - t < 15 and r["scheme"] == "http" and "timed out" in r["note"]


def test_not_signed_in_and_not_installed(ts, tmp_path):
    s, calls, mp = ts
    mp.setenv("FAKE_TS_MODE", "loggedout")
    with pytest.raises(remote.RemoteError, match="not running or not signed in"): remote.remote_on(s)
    mp.setenv("PATH", str(tmp_path / "empty"))
    mp.setattr(remote, "find_tailscale", lambda: None)
    with pytest.raises(remote.RemoteError, match="not installed"): remote.remote_on(s)


def test_both_serve_attempts_failing_is_an_error_and_changes_nothing(ts):
    s, calls, mp = ts
    mp.setenv("FAKE_TS_MODE", "allfail")
    with pytest.raises(remote.RemoteError): remote.remote_on(s)
    assert not s.config_path.exists() and s.remote_hosts == []


def test_off_resets_and_clears_settings(ts):
    s, calls, _ = ts
    remote.remote_on(s)
    r = remote.remote_off(s)
    assert r["reset"] is True and ["serve", "--https=443", "off"] in calls() and ["serve", "--http=80", "off"] in calls()
    assert not any(c[:2] == ["serve", "reset"] for c in calls())    # never wipes the user's other serve config
    assert json.loads(s.config_path.read_text())["remote_hosts"] == [] and s.remote_url == ""


def test_cli_commands(ts, capsys):
    s, calls, mp = ts
    mp.setattr(cli, "_plat", lambda: type("P", (), {"service_status": lambda self: {"active": False, "supported": False},
                                                     "service_control": lambda self, a: {"ok": False}})())
    assert cli.cmd_remote(s, ["on"]) == 0
    out = capsys.readouterr().out
    assert "https://fakebox.tail1234.ts.net" in out and "Restart the dashboard" in out
    assert cli.cmd_remote(s, ["status"]) == 0
    out = capsys.readouterr().out
    assert "Running" in out and "fakebox.tail1234.ts.net" in out and "tailnet only" in out
    assert cli.cmd_remote(s, ["off"]) == 0 and s.remote_hosts == []
    assert cli.cmd_remote(s, ["bogus"]) == 2
    mp.setenv("FAKE_TS_MODE", "loggedout")
    assert cli.cmd_remote(s, ["on"]) == 1 and "not signed in" in capsys.readouterr().err
