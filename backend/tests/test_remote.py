"""Remote access through tailscale serve: identity + device-token rules, local-only endpoints. SYNTHETIC data only."""
from fastapi.testclient import TestClient
from ccc.api import create_app
from ccc.config import validate_settings
from conftest import Env, link_device

REMOTE = "laptop.example.ts.net"
TS = {"host": REMOTE, "tailscale-user-login": "someone@example.com"}


def client(tmp_path, remote=(REMOTE,)):
    env = Env(tmp_path, remote_hosts=list(remote))
    (env.settings.frontend_dist).mkdir(parents=True, exist_ok=True)
    (env.settings.frontend_dist / "index.html").write_text("<html><head></head><body>app</body></html>")
    app = create_app(env.settings, start_services=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.token = env.settings.token_path.read_text().strip()
    c.settings = env.settings
    c.bearer = {**TS, "Authorization": "Bearer " + link_device(env.settings)}
    return c


def test_mobile_summary_shape(tmp_path):
    d = client(tmp_path).get("/api/mobile").json()
    assert {"server_time", "stale", "cpu", "mem", "battery", "net", "disk_io", "storage", "series", "top_cpu", "top_mem", "ai"} <= d.keys()
    assert d["ai"] is None or {"today", "limits", "sessions", "alerts"} <= d["ai"].keys()


def test_old_phone_pwa_and_apk_routes_are_gone(tmp_path):
    c = client(tmp_path)
    assert not hasattr(__import__("ccc.api", fromlist=["x"]), "MOBILE_FILES")
    assert b"application/vnd.android" not in c.get("/m/LaptopMonitor.apk").headers.get("content-type", "").encode()


def test_remote_get_allowed_with_identity_and_device_token(tmp_path):
    c = client(tmp_path)
    assert c.get("/api/mobile", headers=c.bearer).status_code == 200
    assert c.get("/api/health", headers={**c.bearer, "host": REMOTE.upper()}).status_code == 200


def test_remote_without_bearer_is_401(tmp_path):
    c = client(tmp_path)
    r = c.get("/api/mobile", headers=TS)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert c.get("/api/mobile", headers={**TS, "Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/mobile", headers={**TS, "Authorization": "Basic abc"}).status_code == 401
    assert c.get("/", headers=TS).status_code == 401


def test_remote_requires_identity_and_rejects_funnel(tmp_path):
    c = client(tmp_path)
    no_id = {"host": REMOTE, "Authorization": c.bearer["Authorization"]}
    assert c.get("/api/mobile", headers=no_id).status_code == 403
    assert c.get("/api/mobile", headers={**c.bearer, "tailscale-funnel-request": "?1"}).status_code == 403


def test_remote_is_read_only_even_with_token(tmp_path):
    c = client(tmp_path)
    for m in ("post", "put", "delete", "patch"):
        r = getattr(c, m)("/api/alerts/1/dismiss", headers={**c.bearer, "X-CCC-Token": c.token})
        assert r.status_code == 403 and "read-only" in r.text, m


def test_remote_never_gets_write_token(tmp_path):
    c = client(tmp_path)
    assert c.token not in c.get("/", headers=c.bearer).text
    assert c.token in c.get("/").text  # local desktop view still gets it


def test_pairing_and_device_management_are_local_only(tmp_path):
    c = client(tmp_path)
    for m, p in (("get", "/api/devices"), ("get", "/api/pair/qr?c=ABCDEFGH"), ("post", "/api/pair/start"),
                 ("delete", "/api/devices/1"), ("patch", "/api/devices/1")):
        r = getattr(c, m)(p, headers={**c.bearer, "X-CCC-Token": c.token})
        assert r.status_code == 403 and "only available on the laptop" in r.text, (m, p)


def test_unknown_hosts_still_rejected(tmp_path):
    c = client(tmp_path)
    for h in ("evil.ts.net", "laptop.example.ts.net.evil.com", "x" + REMOTE):
        assert c.get("/api/mobile", headers={"host": h, "tailscale-user-login": "a@b", "Authorization": c.bearer["Authorization"]}).status_code == 403, h
    c2 = client(tmp_path / "none", remote=())
    assert c2.get("/api/mobile", headers=c2.bearer).status_code == 403


def test_remote_hosts_validation():
    ok, err = validate_settings({"remote_hosts": [REMOTE, "laptop.example.ts.net:443"]})
    assert not err and ok["remote_hosts"]
    for bad in (["*.ts.net"], ["localhost.evil"], ["127.0.0.1"], ["UPPER.ts.net"], [""], "laptop.ts.net", [1]):
        assert validate_settings({"remote_hosts": bad})[1], bad
