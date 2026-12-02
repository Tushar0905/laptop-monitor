"""Pairing codes, device tokens and the remote security rules. SYNTHETIC data only."""
import sqlite3
from urllib.parse import parse_qs, urlparse
import pytest
from fastapi.testclient import TestClient
from ccc import pairing
from ccc.api import create_app
from ccc.db import connect, open_db
from ccc.pairing import ALPHABET, Pairing, PairError, hash_token
from conftest import Env

REMOTE = "laptop.example.ts.net"
TS = {"host": REMOTE, "tailscale-user-login": "someone@example.com"}


class Clock:
    def __init__(self): self.t = 1_800_000_000.0
    def __call__(self): return self.t


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "d.sqlite3"; open_db(p).close()
    return p


def mk(db, clock=None):
    return Pairing(lambda: connect(db), clock=clock or Clock())


def test_code_format_unambiguous_alphabet(db):
    p = mk(db)
    for _ in range(50):
        c = p.start()["code"]
        assert len(c) == 8 and set(c) <= set(ALPHABET)
    assert not set("ILO01") & set(ALPHABET)


def test_code_expires_after_10_minutes(db):
    clk = Clock(); p = mk(db, clk)
    c = p.start()
    assert c["ttl_s"] == 600
    clk.t += 601
    with pytest.raises(PairError) as e: p.redeem(c["code"], "Phone")
    assert e.value.status == 403
    c2 = p.start()["code"]; clk.t += 599
    token, dev = p.redeem(c2, "Phone")      # still valid just before expiry
    assert token and dev["id"] == 1


def test_code_is_single_use_and_case_and_dash_insensitive(db):
    p = mk(db)
    code = p.start()["code"]
    p.redeem(code.lower()[:4] + "-" + code.lower()[4:], "A")
    with pytest.raises(PairError): p.redeem(code, "B")
    assert len(p.list()) == 1


def test_rate_limit_locks_pairing_for_10_minutes(db):
    clk = Clock(); p = mk(db, clk)
    good = p.start()["code"]
    for i in range(5):
        with pytest.raises(PairError) as e: p.redeem("WRONGCOD", "x")
        assert e.value.status == 403
    with pytest.raises(PairError) as e: p.redeem(good, "x")        # even the right code is refused while locked
    assert e.value.status == 429 and 590 <= e.value.retry_after <= 601
    clk.t += 601
    c = p.start()["code"]
    assert p.redeem(c, "x")[0]                                      # unlocked again


def test_only_hash_of_token_is_stored(db):
    p = mk(db)
    token, dev = p.redeem(p.start()["code"], "My phone")
    raw = sqlite3.connect(db)
    rows = raw.execute("SELECT * FROM devices").fetchall()
    assert len(rows) == 1 and token not in " ".join(str(x) for x in rows[0])
    assert rows[0][2] == hash_token(token) == __import__("hashlib").sha256(token.encode()).hexdigest()
    assert len(token) >= 43     # token_urlsafe(32)
    assert p.authenticate(token)["name"] == "My phone" and p.authenticate(token + "x") is None and p.authenticate("") is None


def test_revoke_and_upload_toggle_and_last_seen(db):
    clk = Clock(); p = mk(db, clk)
    token, dev = p.redeem(p.start()["code"], "P")
    assert p.list()[0]["last_seen"] is None
    assert p.authenticate(token)["can_upload"] is True
    assert p.list()[0]["last_seen"] == int(clk.t * 1000)
    assert p.set_upload(dev["id"], False) and p.authenticate(token)["can_upload"] is False
    assert p.revoke(dev["id"]) and p.authenticate(token) is None and not p.revoke(dev["id"])


def test_device_name_is_cleaned(db):
    p = mk(db)
    _, d = p.redeem(p.start()["code"], "  a\n\tb" + "x" * 200)
    assert "\n" not in d["name"] and len(d["name"]) <= 60
    _, d = p.redeem(p.start()["code"], None)
    assert d["name"] == "Phone"


# ------------------------------------------------------------------ over HTTP
def client(tmp_path, **over):
    env = Env(tmp_path, remote_hosts=[REMOTE], remote_url=f"https://{REMOTE}", laptop_name="Test Laptop", **over)
    env.settings.frontend_dist.mkdir(parents=True, exist_ok=True)
    c = TestClient(create_app(env.settings, start_services=False), base_url="http://127.0.0.1:8765")
    c.H = {"X-CCC-Token": env.settings.token_path.read_text().strip()}
    return c


def start(c): return c.post("/api/pair/start", headers=c.H)


def test_pair_start_requires_local_token_and_returns_link_and_qr(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/pair/start").status_code == 403
    d = start(c).json()
    assert len(d["code"]) == 8 and d["ttl_s"] == 600 and d["remote_ready"]
    u = urlparse(d["link"]); q = parse_qs(u.query)
    assert u.scheme == "laptopmonitor" and u.netloc == "pair"
    assert q == {"u": [f"https://{REMOTE}"], "c": [d["code"]], "n": ["Test Laptop"]}
    r = c.get("/api/pair/qr", params={"c": d["code"]})
    assert r.status_code == 200 and r.headers["content-type"] == "image/svg+xml" and r.text.lstrip().startswith("<svg") and "http" not in r.text.replace("http://www.w3.org", "")
    assert c.get("/api/pair/qr", params={"c": "x"}).status_code == 400


def test_pair_start_warns_when_remote_is_off(tmp_path):
    env = Env(tmp_path); env.settings.frontend_dist.mkdir(parents=True, exist_ok=True)
    c = TestClient(create_app(env.settings, start_services=False), base_url="http://127.0.0.1:8765")
    d = c.post("/api/pair/start", headers={"X-CCC-Token": env.settings.token_path.read_text().strip()}).json()
    assert d["url"] is None and not d["remote_ready"] and d["warning"]


def test_full_flow_remote_pair_then_bearer_get(tmp_path):
    c = client(tmp_path)
    code = start(c).json()["code"]
    r = c.post("/api/pair", json={"code": code, "name": "Pixel"}, headers=TS)          # remote, no bearer, no token
    assert r.status_code == 200
    tok = r.json()["token"]
    assert r.json()["device"]["name"] == "Pixel" and r.json()["laptop_name"] == "Test Laptop"
    auth = {**TS, "Authorization": f"Bearer {tok}"}
    assert c.get("/api/mobile", headers=auth).status_code == 200
    assert c.get("/api/mobile", headers=TS).status_code == 401
    devs = c.get("/api/devices").json()["devices"]
    assert devs[0]["name"] == "Pixel" and devs[0]["last_seen"] and "token" not in str(devs)
    # reuse of the code fails
    assert c.post("/api/pair", json={"code": code, "name": "Again"}, headers=TS).status_code == 403
    # revoke -> token no longer works
    assert c.delete(f"/api/devices/{devs[0]['id']}", headers=c.H).status_code == 200
    assert c.get("/api/mobile", headers=auth).status_code == 401
    assert c.delete("/api/devices/999", headers=c.H).status_code == 404


def test_pair_endpoint_remote_rules(tmp_path):
    c = client(tmp_path)
    body = {"code": "ABCDEFGH", "name": "x"}
    assert c.post("/api/pair", json=body, headers={"host": REMOTE}).status_code == 403                           # no tailnet identity
    assert c.post("/api/pair", json=body, headers={**TS, "tailscale-funnel-request": "?1"}).status_code == 403   # funnel
    assert c.post("/api/pair", json=body, headers={**TS, "Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/pair", json=body, headers={"host": "evil.example.com"}).status_code == 403              # wrong host
    assert c.post("/api/pair", json={"nope": 1}, headers=TS).status_code == 400


def test_pair_rate_limit_over_http(tmp_path):
    c = client(tmp_path)
    code = start(c).json()["code"]
    for _ in range(5):
        assert c.post("/api/pair", json={"code": "ZZZZZZZZ", "name": "x"}, headers=TS).status_code == 403
    r = c.post("/api/pair", json={"code": code, "name": "x"}, headers=TS)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert c.get("/api/devices").json()["pairing_locked_s"] > 0


def test_can_upload_enforced_and_patch(tmp_path):
    share = tmp_path / "share"; share.mkdir()
    c = client(tmp_path / "e", share_dir=str(share), upload_min_free_gb=0)
    tok = c.post("/api/pair", json={"code": start(c).json()["code"], "name": "P"}, headers=TS).json()["token"]
    auth = {**TS, "Authorization": f"Bearer {tok}"}
    did = c.get("/api/devices").json()["devices"][0]["id"]
    assert c.post("/api/files/upload", params={"name": "a.txt"}, content=b"hi", headers=auth).status_code == 200
    assert c.patch(f"/api/devices/{did}", json={"can_upload": False}, headers=c.H).status_code == 200
    assert c.post("/api/files/upload", params={"name": "b.txt"}, content=b"hi", headers=auth).status_code == 403
    assert c.get("/api/files", headers=auth).status_code == 200
    assert c.patch(f"/api/devices/{did}", json={"can_upload": "yes"}, headers=c.H).status_code == 400
    assert c.patch("/api/devices/999", json={"can_upload": True}, headers=c.H).status_code == 404
    assert c.patch(f"/api/devices/{did}", json={"can_upload": True}).status_code == 403    # local writes need the dashboard token
    assert c.post("/api/files/upload", params={"name": "c.txt"}, content=b"hi", headers=auth).status_code == 403   # still off
    assert c.patch(f"/api/devices/{did}", json={"can_upload": True}, headers=c.H).status_code == 200
    assert c.post("/api/files/upload", params={"name": "c.txt"}, content=b"hi", headers=auth).status_code == 200


def test_upload_logins_rule_is_gone():
    from ccc.config import DEFAULTS, validate_settings
    assert "upload_logins" not in DEFAULTS and validate_settings({"upload_logins": ["a@b.c"]})[1]


# ------------------------------------------------------------------ review regressions (phase 1 security review)
PROXY = {"x-forwarded-for": "100.64.0.9", "x-forwarded-proto": "https", "tailscale-user-login": "stranger@example.com"}


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "evil.example.com"])
def test_proxied_request_with_spoofed_local_host_is_refused(tmp_path, host):
    """tailscale serve passes the client's Host through: a tailnet peer sending Host: 127.0.0.1 must not be treated as local."""
    c = client(tmp_path)
    tok = c.H["X-CCC-Token"]
    (c.app.state.svc.s.frontend_dist / "index.html").write_text("<html><head></head><body></body></html>")
    for hdr in ({**PROXY, "x-forwarded-host": host}, {"x-forwarded-for": "100.64.0.9"}, {"forwarded": "for=100.64.0.9"},
                {"tailscale-user-login": "x@example.com"}):
        r = c.get("/", headers={**hdr, "host": host})
        assert r.status_code == 403 and tok not in r.text
        assert c.get("/api/devices", headers={**hdr, "host": host}).status_code == 403
        assert c.post("/api/pair/start", headers={**hdr, "host": host, **c.H}).status_code == 403
    # the real local dashboard still gets its token
    assert tok in c.get("/").text


def test_local_only_routes_refused_remotely_even_with_bearer_and_path_tricks(tmp_path):
    from ccc.api import is_local_only
    c = client(tmp_path)
    tok = c.post("/api/pair", json={"code": start(c).json()["code"], "name": "P"}, headers=TS).json()["token"]
    auth = {**TS, "Authorization": f"Bearer {tok}"}
    for p in ["/api/settings", "/api/settings/", "/api/devices", "/api/devices/", "/API/Devices", "/api/./devices",
              "/api/x/../devices", "/api%2Fdevices", "/api/devices?x=1", "/api/pair/qr?c=ABCDEFGH", "/api/settings?x=/"]:
        assert c.get(p, headers=auth).status_code == 403, p
        assert c.head(p, headers=auth).status_code == 403, p
    for p in ["//api/devices", "/api//devices/", "///api/settings", "/api/devices/1"]:
        assert is_local_only(p), p
    assert not is_local_only("/api/settingsx") and not is_local_only("/api/pair") and not is_local_only("/api/mobile")
    assert c.get("/api/mobile", headers=auth).status_code == 200
    r = c.get("/", headers=auth)
    assert r.status_code == 200 and c.H["X-CCC-Token"] not in r.text


def test_pair_body_is_capped(tmp_path):
    c = client(tmp_path)
    r = c.post("/api/pair", content=b'{"code":"' + b"A" * 10_000 + b'"}', headers={**TS, "content-type": "application/json"})
    assert r.status_code == 413
    code = start(c).json()["code"]
    assert c.post("/api/pair", json={"code": code, "name": "ok"}, headers=TS).status_code == 200


def test_new_code_lifts_a_lock_caused_by_a_peer(db):
    clk = Clock(); p = mk(db, clk)
    for _ in range(5):
        with pytest.raises(PairError): p.redeem("WRONGCOD", "x")
    assert p.locked_for() > 0
    code = p.start()["code"]                     # owner presses "Link a phone" again (local only)
    assert p.locked_for() == 0 and p.redeem(code, "x")[0]


def test_event_stream_ends_for_a_revoked_device(tmp_path, monkeypatch):
    import ccc.api as api_mod
    monkeypatch.setattr(api_mod, "SSE_RECHECK_S", 0.0)
    c = client(tmp_path)
    tok = c.post("/api/pair", json={"code": start(c).json()["code"], "name": "P"}, headers=TS).json()["token"]
    svc = c.app.state.svc
    assert svc.pairing.exists(1) and not svc.pairing.exists(99)
    monkeypatch.setattr(svc.pairing, "exists", lambda dev_id: False)    # revoked after the stream was authorised
    r = c.get("/api/stream", headers={**TS, "Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and r.text == ": connected\n\n"


def test_remote_process_detail_omits_full_command_and_cwd(tmp_path):
    import os
    c = client(tmp_path)
    tok = c.post("/api/pair", json={"code": start(c).json()["code"], "name": "P"}, headers=TS).json()["token"]
    sm = c.app.state.svc.sysmon
    pid = os.getpid()
    sm.procs = [{"pid": pid, "name": "python3", "command": "python3 app.py --x [redacted]", "cpu": 0, "rss": 0}]
    sm._full_cmd = {pid: "python3 app.py --x [redacted] positional-secret-ish"}
    loc = c.get(f"/api/system/processes/{pid}").json()
    assert loc["command_full"] and "cwd" in loc
    rem = c.get(f"/api/system/processes/{pid}", headers={**TS, "Authorization": f"Bearer {tok}"}).json()
    assert rem["command_full"] is None and rem["cwd"] is None and rem["command"] == "python3 app.py --x [redacted]"


def test_websocket_scope_is_refused(tmp_path):
    from starlette.websockets import WebSocketDisconnect
    c = client(tmp_path)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/api/stream", headers=TS) as ws: ws.receive_text()


def test_last_seen_write_failure_does_not_fail_auth(db):
    p = mk(db)
    token, _ = p.redeem(p.start()["code"], "P")
    lock = sqlite3.connect(db, isolation_level=None); lock.execute("BEGIN EXCLUSIVE")
    try:
        quick = Pairing(lambda: _fast(db))            # another writer holds the lock; the last_seen UPDATE fails fast
        assert quick.authenticate(token)["name"] == "P"
    finally: lock.execute("ROLLBACK"); lock.close()


def _fast(db):
    c = sqlite3.connect(db, timeout=0.05, isolation_level=None); c.row_factory = sqlite3.Row; return c
