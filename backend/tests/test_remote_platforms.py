"""remote.py tool discovery and timeout/kill per OS (faked: no real Windows/macOS here)."""
import os, subprocess, sys
import pytest
from ccc import remote


def test_finds_tailscale_on_macos_app_bundle(monkeypatch):
    monkeypatch.setattr(remote.shutil, "which", lambda n: None)
    monkeypatch.setattr(remote.sys, "platform", "darwin")
    monkeypatch.setattr(remote.os, "access", lambda p, m: p == "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    assert remote.find_tailscale() == remote.MAC_APP
    monkeypatch.setattr(remote.os, "access", lambda p, m: p == "/usr/local/bin/tailscale")
    assert remote.find_tailscale() == "/usr/local/bin/tailscale"
    monkeypatch.setattr(remote.os, "access", lambda p, m: False)
    assert remote.find_tailscale() is None


def test_finds_tailscale_in_program_files_on_windows(monkeypatch, tmp_path):
    exe = tmp_path / "Tailscale" / "tailscale.exe"; exe.parent.mkdir(); exe.write_text("")
    monkeypatch.setattr(remote.shutil, "which", lambda n: None)
    monkeypatch.setattr(remote.sys, "platform", "win32")
    for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"): monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    assert remote.find_tailscale() == str(exe)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "nowhere"))
    assert remote.find_tailscale() is None or remote.find_tailscale().endswith("tailscale.exe")


def test_windows_run_uses_new_process_group_and_taskkill_on_timeout(monkeypatch):
    calls = {}
    class P:
        pid = 777; returncode = None
        def __init__(self, argv, **kw): calls["popen"] = kw
        def communicate(self, timeout=None):
            if "n" not in calls: calls["n"] = 1; raise subprocess.TimeoutExpired("x", timeout)
            return "", None
        def kill(self): calls["killed"] = True
    monkeypatch.setattr(remote.sys, "platform", "win32")
    monkeypatch.setattr(remote.subprocess, "Popen", P)
    monkeypatch.setattr(remote.subprocess, "run", lambda argv, **kw: calls.setdefault("run", argv))
    assert remote._run(["tailscale.exe", "serve"], 1) == (None, "")
    flags = calls["popen"]["creationflags"]
    assert flags & 0x200 and flags & 0x08000000 and "start_new_session" not in calls["popen"]
    assert calls["run"] == ["taskkill", "/PID", "777", "/T", "/F"] and calls["killed"]


@pytest.mark.skipif(sys.platform.startswith("win"), reason="posix process groups")
def test_posix_timeout_kills_the_whole_group(tmp_path):
    marker = tmp_path / "child-survived"
    child = tmp_path / "child.py"; child.write_text(f"import time\ntime.sleep(1.5)\nopen({str(marker)!r}, 'w').write('x')\n")
    parent = tmp_path / "parent.py"
    parent.write_text(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {str(child)!r}])\ntime.sleep(30)\n")
    assert remote._run([sys.executable, str(parent)], 0.5) == (None, "")
    import time; time.sleep(2.2)
    assert not marker.exists()
