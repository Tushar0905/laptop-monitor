"""`ccc start` must never install a service; only `install-service` may. Service managers are FAKED: nothing here touches
systemd, launchd or the Windows registry on the machine running the tests."""
import pytest
from ccc import cli
from ccc.config import load_settings


class FakeSvc:
    def __init__(self, supported=True, installed=False, active=False):
        self.supported, self.installed, self.active = supported, installed, active; self.calls = []
    def service_status(self):
        return {"supported": self.supported, "installed": self.installed, "active": self.active, "detail": "fake"}
    def service_install(self, s, python, enable=True): self.calls.append(("install", enable)); self.installed = True; return {"ok": True, "detail": "fake unit"}
    def service_uninstall(self): self.calls.append(("uninstall",)); self.installed = False; return {"ok": True, "detail": "removed"}
    def service_control(self, a): self.calls.append(("control", a)); return {"ok": True, "detail": ""}


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("CCC_DATA_DIR", str(tmp_path / "d")); monkeypatch.setenv("CCC_CONFIG_DIR", str(tmp_path / "c"))
    st = load_settings(); st.port = 8799
    monkeypatch.setattr(cli, "_healthy", lambda s, wait=0: True)
    return st


def plat(monkeypatch, p): monkeypatch.setattr(cli, "_plat", lambda: p); return p


def test_start_without_installed_service_installs_nothing_and_explains(s, monkeypatch, capsys):
    p = plat(monkeypatch, FakeSvc(installed=False))
    assert cli.cmd_start(s, []) == 1
    err = capsys.readouterr().err
    assert "install-service" in err and "serve" in err
    assert p.calls == [] and p.installed is False            # no install, no enable, no start


def test_start_starts_an_installed_service(s, monkeypatch):
    p = plat(monkeypatch, FakeSvc(installed=True, active=False))
    assert cli.cmd_start(s, []) == 0 and p.calls == [("control", "start")]


def test_start_restarts_an_already_active_service(s, monkeypatch):
    p = plat(monkeypatch, FakeSvc(installed=True, active=True))
    assert cli.cmd_start(s, []) == 0 and p.calls == [("control", "restart")]


def test_restart_when_not_installed_does_not_install(s, monkeypatch):
    p = plat(monkeypatch, FakeSvc(installed=False))
    assert cli.cmd_restart(s, []) == 1 and not any(c[0] == "install" for c in p.calls)


def test_install_service_is_the_only_installer(s, monkeypatch, capsys):
    p = plat(monkeypatch, FakeSvc(installed=False))
    assert cli.cmd_install_service(s, []) == 0 and p.calls == [("install", True)]
    assert cli.cmd_start(s, []) == 0 and p.calls[-1] == ("control", "start")


def test_start_without_a_service_manager_uses_background_process(s, monkeypatch):
    plat(monkeypatch, FakeSvc(supported=False))
    started = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)) or type("P", (), {"pid": 4242})())
    monkeypatch.setattr(cli, "_fallback_pid", lambda s: None)
    assert cli.cmd_start(s, []) == 0
    assert started and started[0][0][-2:] == ["ccc.cli", "serve"] and "shell" not in started[0][1]
    assert (s.data_dir / "ccc.pid").read_text() == "4242"


def test_stale_pid_file_never_names_a_foreign_process(s, monkeypatch, capsys):
    """pid reuse: the pid file points at some other program now -> not ours, `stop` must not kill it."""
    import os, subprocess, sys
    plat(monkeypatch, FakeSvc(supported=False))
    s.data_dir.mkdir(parents=True, exist_ok=True)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        cli._pidfile(s).write_text(str(other.pid))
        assert cli._fallback_pid(s) is None
        killed = []
        monkeypatch.setattr(os, "kill", lambda *a: killed.append(a))
        assert cli.cmd_stop(s, []) == 0 and killed == [] and "not running" in capsys.readouterr().out
        cli._pidfile(s).write_text(str(os.getpid() + 10_000_000))          # no such process
        assert cli._fallback_pid(s) is None
    finally:
        monkeypatch.undo()                       # Popen.kill uses os.kill
        other.kill(); other.wait()


def test_pid_file_of_our_server_is_recognised(s, monkeypatch):
    import psutil
    s.data_dir.mkdir(parents=True, exist_ok=True); cli._pidfile(s).write_text("4242")
    monkeypatch.setattr(psutil, "Process", lambda pid: type("P", (), {"cmdline": lambda self: ["python", "-m", "ccc.cli", "serve"]})())
    assert cli._fallback_pid(s) == 4242
