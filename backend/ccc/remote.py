"""Remote access through the user's own Tailscale (official app / system `tailscale` CLI on PATH). Never Funnel.

`tailscale serve --bg --https=443 http://127.0.0.1:<port>` publishes the dashboard to the tailnet only. If the tailnet has
no HTTPS certificates the command can hang, so it runs under a timeout and we fall back to plain HTTP inside the tailnet
(still WireGuard-encrypted). The phone additionally needs a device token (see pairing.py).
"""
from __future__ import annotations
import json, os, shutil, signal, subprocess, sys
from pathlib import Path

from .config import save_settings

SERVE_TIMEOUT_S = 20
MAC_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
MAC_PATHS = (MAC_APP, "/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale")
WIN_REL = Path("Tailscale") / "tailscale.exe"      # C:\Program Files\Tailscale\tailscale.exe


def find_tailscale() -> str | None:
    exe = shutil.which("tailscale")
    if exe: return exe
    if sys.platform == "darwin":
        for p in MAC_PATHS:
            if os.access(p, os.X_OK): return p
    if sys.platform.startswith("win"):
        for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            base = os.environ.get(var)
            if base and (Path(base) / WIN_REL).exists(): return str(Path(base) / WIN_REL)
        if (Path("C:/Program Files") / WIN_REL).exists(): return str(Path("C:/Program Files") / WIN_REL)
    return None


def _kill_tree(p: subprocess.Popen) -> None:
    """Kill the child and everything it started. POSIX: its own process group (setsid). Windows: taskkill /T /F, else kill()."""
    if sys.platform.startswith("win"):
        try:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError): pass
        try: p.kill()
        except OSError: pass
        return
    try: os.killpg(p.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError): pass


def _run(argv: list[str], timeout: float) -> tuple[int | None, str]:
    """(returncode, combined output); returncode None = timed out and the whole process tree was killed."""
    if sys.platform.startswith("win"):
        kw = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    else:
        kw = {"start_new_session": True}
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", stdin=subprocess.DEVNULL, **kw)
    except OSError as e:
        return 127, str(e)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out or ""
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try: p.communicate(timeout=5)
        except Exception: pass
        return None, ""


class RemoteError(Exception):
    pass


def ts_status(ts: str) -> dict:
    rc, out = _run([ts, "status", "--json"], 10)
    try: d = json.loads(out)
    except ValueError: d = {}
    return {"state": d.get("BackendState") or "", "dns": ((d.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()}


def remote_on(settings, restart=None) -> dict:
    ts = find_tailscale()
    if not ts:
        raise RemoteError("The Tailscale app is not installed (no `tailscale` command found). Install it from https://tailscale.com/download "
                          "on this laptop and on your phone, sign in to the same tailnet, then run this again.")
    st = ts_status(ts)
    if st["state"] != "Running":
        raise RemoteError(f"Tailscale is not running or not signed in (state: {st['state'] or 'unknown'}). Open the Tailscale app and sign in.")
    if not st["dns"]:
        raise RemoteError("This device has no tailnet name yet.")
    target = f"http://127.0.0.1:{settings.port}"
    rc, out = _run([ts, "serve", "--bg", "--yes", "--https=443", target], SERVE_TIMEOUT_S)
    if rc == 0:
        scheme, note = "https", None
    else:
        why = "timed out (HTTPS certificates are probably not enabled for your tailnet)" if rc is None else f"failed ({out.strip()[:120]})"
        rc2, out2 = _run([ts, "serve", "--bg", "--yes", "--http=80", target], SERVE_TIMEOUT_S)
        if rc2 != 0:
            raise RemoteError(f"`tailscale serve` {why}; the HTTP fallback also failed ({'timed out' if rc2 is None else out2.strip()[:120]}).")
        scheme = "http"
        note = (f"HTTPS serve {why}. Using HTTP inside the tailnet (still WireGuard-encrypted). "
                "To get HTTPS, enable HTTPS certificates in the Tailscale admin console (DNS page).")
    url = f"{scheme}://{st['dns']}"
    save_settings(settings, {"remote_hosts": [st["dns"]], "remote_url": url})
    settings.apply({"remote_hosts": [st["dns"]], "remote_url": url})
    restarted = restart() if restart else None
    return {"url": url, "host": st["dns"], "scheme": scheme, "note": note, "restarted": restarted}


def remote_off(settings, restart=None) -> dict:
    ts = find_tailscale()
    reset = None
    if ts:
        # Remove only the two handlers `remote on` may have added; `serve reset` would also wipe the user's own,
        # unrelated serve/funnel configuration. A port that was not configured just fails harmlessly.
        rcs = [_run([ts, "serve", flag, "off"], SERVE_TIMEOUT_S)[0] for flag in ("--https=443", "--http=80")]
        reset = any(rc == 0 for rc in rcs)
    save_settings(settings, {"remote_hosts": [], "remote_url": ""})
    settings.apply({"remote_hosts": [], "remote_url": ""})
    return {"reset": reset, "tailscale_found": ts is not None, "restarted": restart() if restart else None}


def remote_status(settings) -> dict:
    ts = find_tailscale()
    d = {"tailscale_found": ts is not None, "remote_hosts": list(settings.remote_hosts), "remote_url": settings.remote_url or None,
         "state": None, "name": None, "serve": None}
    if ts:
        st = ts_status(ts); d["state"], d["name"] = st["state"], st["dns"] or None
        rc, out = _run([ts, "serve", "status"], 10)
        d["serve"] = out.strip() if rc is not None else "timed out"
    return d
