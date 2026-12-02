"""Installers: static checks, plus the uninstall/--purge path run inside a throw-away HOME (no venv, no service: with
nothing installed the uninstaller only deletes files). Install itself is never run here: it would create venvs."""
import os, re, shutil, subprocess, sys
from pathlib import Path
import pytest

INSTALL = Path(__file__).resolve().parents[2] / "install"
SH = (INSTALL / "install.sh").read_text()
PS = (INSTALL / "install.ps1").read_text()


@pytest.mark.skipif(not shutil.which("bash"), reason="bash not available")
def test_install_sh_syntax():
    for f in ("install.sh",):
        assert subprocess.run(["bash", "-n", str(INSTALL / f)], capture_output=True).returncode == 0


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_install_sh_shellcheck():
    assert subprocess.run(["shellcheck", str(INSTALL / "install.sh")], capture_output=True).returncode == 0


def test_no_privilege_escalation_or_remote_code():
    assert not re.search(r"^[^#\n]*(\bsudo\b|pkexec|doas)", SH, re.M)
    assert not re.search(r"RunAs|Start-Process.*-Verb|Invoke-Expression|\biex\b|DownloadString", PS, re.I)
    assert not re.search(r"curl[^\n]*\|\s*(ba)?sh", SH)


def test_both_installers_install_the_service_explicitly_and_check_python():
    for text in (SH, PS):
        assert "install-service" in text and "uninstall-service" in text and "remote on" in text and "3" in text
    assert "MIN_PY_MINOR=11" in SH and "$MinMinor = 11" in PS


def test_uninstall_keeps_data_unless_purged():
    assert "--purge" in SH and "-Purge" in PS



def test_ps1_native_python_code_has_no_double_quotes():
    """Windows PowerShell 5.1 does not escape '"' inside arguments to native programs: they silently disappear."""
    for code in re.findall(r"-c '((?:[^']|'')*)'", PS):
        assert '"' not in code, code
    assert "-Encoding ASCII" not in PS.split("laptop-monitor.pth")[0].rsplit("\n", 3)[-1]


def test_ps1_user_path_is_hkcu_raw_and_launcher_is_relative():
    assert "'Path', 'User'" not in PS and "GetEnvironmentVariable('Path'" not in PS   # would expand REG_EXPAND_SZ entries
    assert "DoNotExpandEnvironmentNames" in PS and "-Type ExpandString" in PS and "HKCU:\\Environment" in PS
    assert "HKLM" not in PS and "Machine" not in PS
    assert "%~dp0..\\venv\\Scripts\\python.exe" in PS


def test_ps1_purge_is_guarded():
    assert re.search(r"if \(\$Purge\) \{ Remove-DataDir \$Data", PS) and "Remove-Item -Recurse -Force $Data" not in PS
    assert "$forbidden" in PS and "pyvenv.cfg" in PS and "backend\\ccc\\cli.py" in PS


def _uninstall(home: Path, data: Path):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "CCC_DATA_DIR": str(data),
           "CCC_CONFIG_DIR": str(home / "cfg"), "XDG_CONFIG_HOME": str(home / "xdg")}
    return subprocess.run(["bash", str(INSTALL / "install.sh"), "--uninstall", "--purge"], env=env, capture_output=True, text=True,
                          timeout=60)


POSIX_BASH = pytest.mark.skipif(sys.platform.startswith("win") or not shutil.which("bash"), reason="bash installer (Linux/macOS)")


@POSIX_BASH
def test_purge_never_deletes_home_or_root(tmp_path):
    home = tmp_path / "home"; home.mkdir(); (home / "precious.txt").write_text("x")
    (home / "venv").mkdir(); (home / "venv" / "mine").write_text("x")             # the user's own venv, not ours
    (home / "app").mkdir()
    r = _uninstall(home, home)
    assert r.returncode == 0 and "Not deleting" in r.stdout
    assert (home / "precious.txt").exists() and (home / "venv" / "mine").exists() and (home / "app").exists()
    assert "Not deleting /" in _uninstall(home, Path("/")).stdout


@POSIX_BASH
def test_purge_of_a_shared_custom_dir_removes_only_our_files(tmp_path):
    home = tmp_path / "home"; d = home / "Documents"; (d / "logs").mkdir(parents=True)
    for n in ("ccc.sqlite3", "ccc.sqlite3-wal", "token", "settings.json", "export-events.csv", "notes.txt"): (d / n).write_text("x")
    r = _uninstall(home, d)
    assert r.returncode == 0 and sorted(os.listdir(d)) == ["notes.txt"] and "Kept" in r.stdout


@POSIX_BASH
def test_purge_of_a_dedicated_dir_removes_it_and_leaves_foreign_launcher(tmp_path):
    home = tmp_path / "home"; d = home / "lm-data"; (d / "venv").mkdir(parents=True); (d / "venv" / "pyvenv.cfg").write_text("")
    (d / "ccc.sqlite3").write_text("x")
    (home / ".local" / "bin").mkdir(parents=True); (home / ".local" / "bin" / "ccc").write_text("#!/bin/sh\necho someone else's tool\n")
    r = _uninstall(home, d)
    assert r.returncode == 0 and not d.exists()
    assert (home / ".local" / "bin" / "ccc").exists() and "Leaving" in r.stdout


@pytest.mark.skipif(not shutil.which("pwsh"), reason="PowerShell 7 not installed")
def test_ps1_remove_data_dir_guard_runs(tmp_path):
    """Runs the real Remove-DataDir function from install.ps1 (extracted through the PowerShell parser)."""
    h = tmp_path / "h"; (h / "def").mkdir(parents=True); (h / "shared" / "logs").mkdir(parents=True)
    (h / "keep.txt").write_text("x"); (h / "def" / "x").write_text("x")
    for n in ("token", "export-a.csv", "mine.txt"): (h / "shared" / n).write_text("x")
    script = tmp_path / "t.ps1"
    script.write_text(r"""param($Root, $Installer)
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Installer, [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
    if ($f.Name -in 'Say', 'Remove-DataDir') { . ([scriptblock]::Create($f.Extent.Text)) } }
$env:USERPROFILE = "$Root/h"; $DefaultData = "$Root/h/def"
Remove-DataDir "$Root/h"; Remove-DataDir "$Root/h/shared"; Remove-DataDir "$Root/h/def"; Remove-DataDir ''
""")
    r = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script), "-Root", str(tmp_path),
                        "-Installer", str(INSTALL / "install.ps1")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (h / "keep.txt").exists() and not (h / "def").exists() and sorted(os.listdir(h / "shared")) == ["mine.txt"]
