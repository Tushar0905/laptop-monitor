"""Live session registry from <claude_dir>/sessions/<pid>.json. Never reads .key files."""
from __future__ import annotations
import json, os, re
from pathlib import Path

_PID_FILE = re.compile(r"^(\d+)\.json$")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class LiveSessions:
    def __init__(self, settings, bus=None):
        self.s = settings
        self.bus = bus
        self._sig = None
        self.sessions: list[dict] = []

    def scan(self) -> list[dict]:
        d = self.s.sessions_dir
        out = []
        if d.is_dir():
            try: names = os.listdir(d)
            except OSError: names = []
            for fn in names:
                m = _PID_FILE.match(fn)
                if not m: continue
                try:
                    with open(d / fn, "rb") as f:
                        j = json.loads(f.read(65536))
                except (OSError, ValueError):
                    continue
                if not isinstance(j, dict): continue
                pid = int(m.group(1))
                if not pid_alive(pid): continue
                cwd = j.get("cwd") if isinstance(j.get("cwd"), str) else None
                out.append({"pid": pid, "session_id": j.get("sessionId"), "cwd": cwd,
                            "project_name": os.path.basename(cwd.rstrip("/")) if cwd else None,
                            "status": j.get("status"), "updated_at": j.get("updatedAt"), "kind": j.get("kind"),
                            "version": j.get("version")})
        out.sort(key=lambda x: x["pid"])
        return out

    def poll(self) -> list[dict]:
        self.sessions = self.scan()
        sig = [(x["pid"], x["session_id"], x["status"], x["updated_at"]) for x in self.sessions]
        if sig != self._sig:
            first = self._sig is None
            self._sig = sig
            if self.bus and not first: self.bus.publish("live", {"count": len(self.sessions)})
        return self.sessions

    def active_ids(self) -> set[str]:
        return {x["session_id"] for x in self.sessions if x["session_id"]}
