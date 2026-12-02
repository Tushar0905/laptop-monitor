"""Optional Anthropic Admin API connector. Off unless CCC_ANTHROPIC_ADMIN_KEY is set. Key never stored/logged."""
from __future__ import annotations
import json, logging, os, sqlite3, time
import httpx

log = logging.getLogger("ccc.admin_api")
BASE = "https://api.anthropic.com"


class AdminApi:
    def __init__(self, conn_factory, key: str | None = None, transport=None):
        self._conn = conn_factory
        self._key = key if key is not None else os.environ.get("CCC_ANTHROPIC_ADMIN_KEY")
        self._transport = transport
        self.status = "not_configured" if not self._key else "ok"
        self.detail = "Set CCC_ANTHROPIC_ADMIN_KEY to enable (API organisations only)." if not self._key else ""
        self.last_seen = None

    @property
    def configured(self): return bool(self._key)

    def refresh(self) -> dict:
        if not self._key:
            return {"status": self.status, "detail": self.detail}
        headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01"}
        end = int(time.time()); start = end - 7 * 86400
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        data = {}
        try:
            with httpx.Client(base_url=BASE, headers=headers, timeout=20, transport=self._transport) as c:
                for name, path in (("usage", "/v1/organizations/usage_report/messages"),
                                   ("cost", "/v1/organizations/cost_report")):
                    r = c.get(path, params={"starting_at": iso(start), "ending_at": iso(end), "bucket_width": "1d"})
                    if r.status_code in (401, 403):
                        self.status, self.detail = "error", f"Admin API rejected the credentials (HTTP {r.status_code})."
                        return {"status": self.status, "detail": self.detail}
                    r.raise_for_status()
                    data[name] = r.json()
        except httpx.HTTPStatusError as e:
            self.status, self.detail = "error", f"Admin API request failed (HTTP {e.response.status_code})."
            return {"status": self.status, "detail": self.detail}
        except Exception as e:  # network etc.; message never includes headers
            self.status, self.detail = "error", f"Admin API unreachable ({e.__class__.__name__})."
            return {"status": self.status, "detail": self.detail}
        self.status, self.detail, self.last_seen = "ok", "Admin API reachable.", int(time.time() * 1000)
        try:
            conn = self._conn()
            conn.execute("INSERT INTO kv VALUES('admin_api_data',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (json.dumps(data)[:2_000_000],))
            conn.close()
        except sqlite3.Error:
            pass
        return {"status": "ok", "detail": self.detail}

    def source(self) -> dict:
        return {"id": "admin_api", "name": "Anthropic Admin API", "status": self.status, "detail": self.detail,
                "last_seen": self.last_seen}
