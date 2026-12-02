"""Phone pairing and device tokens.

A pairing code is 8 characters from an unambiguous alphabet, valid 10 minutes, single use. Redeeming it returns a random
256-bit device token; only its SHA-256 hash is stored. After 5 failed redemptions pairing is locked for 10 minutes
(the attempts arrive through the local Tailscale proxy, so the limit is global, not per address). Starting a new code is
a local-only owner action and lifts the lock, so a tailnet peer that keeps sending bad codes cannot lock the owner out:
each code still gets at most MAX_FAILS guesses against 31^8 (~8.5e11) possibilities.
"""
from __future__ import annotations
import hashlib, secrets, sqlite3, threading, time
from urllib.parse import quote

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # no I, L, O, 0, 1
CODE_LEN = 8
CODE_TTL_S = 600
MAX_FAILS = 5
LOCK_S = 600
MAX_NAME = 60


class PairError(Exception):
    def __init__(self, status: int, msg: str, retry_after: int | None = None):
        super().__init__(msg); self.status, self.msg, self.retry_after = status, msg, retry_after


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(c for c in (code or "").upper() if c.isalnum())


def clean_name(name) -> str:
    n = " ".join(str(name or "").split())[:MAX_NAME]
    return "".join(c for c in n if c.isprintable()) or "Phone"


class Pairing:
    def __init__(self, conn_factory, clock=time.time):
        self.conn_factory, self.clock = conn_factory, clock
        self._lock = threading.Lock()
        self._codes: dict[str, float] = {}      # sha256(code) -> expiry (epoch s); the code itself is never kept
        self._fails = 0
        self._locked_until = 0.0

    # ------------------------------------------------------------------ codes
    def start(self) -> dict:
        now = self.clock()
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
        with self._lock:
            self._fails, self._locked_until = 0, 0.0     # owner action (local only): lift any lock a peer caused
            self._codes = {h: e for h, e in self._codes.items() if e > now}
            self._codes[hash_token(code)] = now + CODE_TTL_S
        return {"code": code, "expires_at": int((now + CODE_TTL_S) * 1000), "ttl_s": CODE_TTL_S}

    def redeem(self, code: str, name) -> tuple[str, dict]:
        """Exchange a valid code for a new device token. Returns (token, device)."""
        now = self.clock()
        with self._lock:
            if now < self._locked_until:
                raise PairError(429, "too many failed attempts; pairing is locked", int(self._locked_until - now) + 1)
            h = hash_token(normalize_code(code))
            exp = self._codes.pop(h, None)            # single use: removed even if it turns out to be expired
            if exp is None or exp <= now:
                self._fails += 1
                if self._fails >= MAX_FAILS:
                    self._locked_until = now + LOCK_S; self._fails = 0
                    self._codes.clear()
                raise PairError(403, "invalid or expired pairing code")
            self._fails = 0
        token = secrets.token_urlsafe(32)
        name = clean_name(name)
        c = self.conn_factory()
        try:
            cur = c.execute("INSERT INTO devices(name, token_hash, created_at, last_seen, can_upload) VALUES(?,?,?,?,1)",
                            (name, hash_token(token), int(now * 1000), None))
            dev = {"id": cur.lastrowid, "name": name}
        finally: c.close()
        return token, dev

    def locked_for(self) -> int:
        return max(0, int(self._locked_until - self.clock()))

    # ------------------------------------------------------------------ devices
    def authenticate(self, token: str) -> dict | None:
        """Device row for a bearer token (and record last_seen, at most one write per 30 s per device)."""
        if not token or len(token) > 200: return None
        c = self.conn_factory()
        try:
            r = c.execute("SELECT id, name, can_upload, last_seen FROM devices WHERE token_hash=?", (hash_token(token),)).fetchone()
            if r is None: return None
            now = int(self.clock() * 1000)
            if r["last_seen"] is None or now - r["last_seen"] > 30_000:
                try: c.execute("UPDATE devices SET last_seen=? WHERE id=?", (now, r["id"]))
                except sqlite3.OperationalError: pass      # busy database: last_seen is informational, auth still succeeds
            return {"id": r["id"], "name": r["name"], "can_upload": bool(r["can_upload"])}
        finally: c.close()

    def exists(self, dev_id: int) -> bool:
        c = self.conn_factory()
        try: return c.execute("SELECT 1 FROM devices WHERE id=?", (dev_id,)).fetchone() is not None
        finally: c.close()

    def list(self) -> list[dict]:
        c = self.conn_factory()
        try:
            return [{"id": r["id"], "name": r["name"], "created_at": r["created_at"], "last_seen": r["last_seen"],
                     "can_upload": bool(r["can_upload"])} for r in c.execute("SELECT * FROM devices ORDER BY id")]
        finally: c.close()

    def revoke(self, dev_id: int) -> bool:
        c = self.conn_factory()
        try: return c.execute("DELETE FROM devices WHERE id=?", (dev_id,)).rowcount > 0
        finally: c.close()

    def set_upload(self, dev_id: int, allowed: bool) -> bool:
        c = self.conn_factory()
        try: return c.execute("UPDATE devices SET can_upload=? WHERE id=?", (1 if allowed else 0, dev_id)).rowcount > 0
        finally: c.close()


def deep_link(url: str | None, code: str, name: str) -> str:
    return f"laptopmonitor://pair?u={quote(url or '', safe='')}&c={quote(code, safe='')}&n={quote(name, safe='')}"


def qr_svg(text: str) -> str:
    """SVG of a QR code, rendered locally (segno); no external service."""
    import io, segno
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=6, border=2, xmldecl=False, svgns=True, nl=False, dark="#000000", light="#ffffff")
    return buf.getvalue().decode()
