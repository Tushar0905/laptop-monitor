"""De-personalised defaults: nothing of the private build leaks into a fresh install."""
import re, subprocess
from pathlib import Path
from ccc import config, paths
from ccc.config import DEFAULTS, load_settings, validate_settings

ROOT = Path(__file__).resolve().parents[2]


def test_default_port_does_not_collide_with_private_instance():
    assert DEFAULTS["port"] == 8765 and load_settings().port == 8765


def test_data_cap_is_off_by_default_and_optional():
    s = load_settings()
    assert s.data_cap_gb == 0 and s.data_alert_gb == 0 and s.billing_day == 1
    assert s.remote_hosts == [] and s.remote_url == "" and s.laptop_name == ""
    ok, err = validate_settings({"data_cap_gb": 500, "data_alert_gb": 400, "billing_day": 11})
    assert not err and ok["billing_day"] == 11
    assert validate_settings({"data_cap_gb": -1})[1]


def test_cap_alerts_never_fire_when_off(tmp_path):
    import time
    from ccc.db import connect, open_db
    from ccc.netmon import NetMonitor
    db = tmp_path / "x.sqlite3"; open_db(db).close()
    class A:
        made = []
        def _create(self, *a): self.made.append(a); return True
    a = A()
    m = NetMonitor(lambda: connect(db), None, sweep=False, settings=load_settings(), alerts=a)
    m.check_cap(time.time())
    assert a.made == [] and m.cycle(time.time())["cap_enabled"] is False


def test_dirs_come_from_per_os_helper_not_the_repo(tmp_path, monkeypatch):
    monkeypatch.delenv("CCC_DATA_DIR"); monkeypatch.delenv("CCC_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path)); monkeypatch.delenv("XDG_DATA_HOME", raising=False); monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    import sys
    if sys.platform.startswith("linux"):
        s = load_settings()
        assert s.data_dir == tmp_path / ".local" / "share" / "laptop-monitor"
        assert s.config_path == tmp_path / ".config" / "laptop-monitor" / "settings.json"
        assert s.pricing_path.exists() and ROOT not in s.data_dir.parents


def test_claude_module_follows_projects_dir(tmp_path):
    s = load_settings(overrides={"claude_dir": str(tmp_path)})
    assert s.claude_module is False
    (tmp_path / "projects").mkdir()
    assert s.claude_module is True


# the public application id (Android package, macOS LaunchAgent label) legitimately contains the developer's GitHub handle
APP_ID = re.compile(r"io[./]github[./]tushar0905[./]laptopmonitor|github\.com/Tushar0905/laptop-monitor", re.I)
PRIVATE = re.compile(r"[\w.+-]+@(?!example\.com\b|batinfotech\.dpdns\.org\b)[\w-]+\.[a-z]{2,}|[/]home[/]\w+|tail[0-9a-f]{6}\.ts\.net", re.I)


def test_no_private_strings_anywhere_in_the_tree():
    bad = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(x in p.parts for x in (".venv", "node_modules", "dist", "__pycache__", ".git", ".pytest_cache")): continue
        if p.relative_to(ROOT).parts[:2] in (("android", "build"), ("android", "deliverables"), ("android", ".gradle")): continue   # gitignored build output
        if p.name in ("package-lock.json", "test_defaults.py", "PLAN.md") or p.suffix in (".png", ".ico", ".apk", ".jar"): continue
        try: txt = p.read_text()
        except (UnicodeDecodeError, OSError): continue
        for i, line in enumerate(txt.splitlines(), 1):
            if PRIVATE.search(APP_ID.sub("", line)): bad.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)
