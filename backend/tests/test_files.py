"""File sharing (list/download/upload) and the narrow remote-upload security rule. SYNTHETIC data and fake logins only."""
import os, time
import pytest
from fastapi.testclient import TestClient
from ccc import files as F
from ccc.api import create_app
from conftest import POSIX_ONLY, Env, link_device

REMOTE = "laptop.example.ts.net"
LOGIN = "alice@example.com"
TS = {"host": REMOTE, "tailscale-user-login": LOGIN}   # tailnet identity only; device tokens are added per test
_REAL_NOTIFY = F.notify_received  # the autouse fixture below stubs it out


def setup(tmp_path, **over):
    share = tmp_path / "share"; share.mkdir(exist_ok=True)
    opts = dict(remote_hosts=[REMOTE], share_dir=str(share), upload_min_free_gb=0)
    opts.update(over)
    env = Env(tmp_path, **opts)
    env.settings.frontend_dist.mkdir(parents=True, exist_ok=True)
    app = create_app(env.settings, start_services=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.token = env.settings.token_path.read_text().strip()
    c.share = share
    c.env = env
    c.bearer = {**TS, "Authorization": "Bearer " + link_device(env.settings)}   # a linked phone, uploads on
    return c


@pytest.fixture(autouse=True)
def _no_notify(monkeypatch):
    monkeypatch.setattr(F, "notify_received", lambda name: None)


def up(c, name, data, headers=None, **kw):
    h = {"X-CCC-Token": c.token, "Content-Type": "application/octet-stream", **(headers or {})}
    return c.post("/api/files/upload", params={"name": name}, content=data, headers=h, **kw)


def test_settings_defaults_and_validation():
    from ccc.config import DEFAULTS, validate_settings
    assert "upload_logins" not in DEFAULTS and DEFAULTS["upload_max_gb"] == 4
    assert DEFAULTS["upload_min_free_gb"] == 3 and DEFAULTS["share_dir"] == "~/Downloads"
    ok, err = validate_settings({"upload_max_gb": 1, "upload_min_free_gb": 0, "share_dir": "~/x"})
    assert not err
    assert validate_settings({"upload_logins": [LOGIN]})[1] and validate_settings({"upload_max_gb": 0})[1]


def test_listing_order_hidden_and_part(tmp_path):
    c = setup(tmp_path)
    now = time.time()
    for i, n in enumerate(["old.txt", "mid.txt", "new.txt", ".hidden", "x.part"]):
        (c.share / n).write_text("hi"); os.utime(c.share / n, (now - 100 + i * 10,) * 2)
    (c.share / "dir").mkdir(); os.utime(c.share / "dir", (now - 100 + 25,) * 2)
    d = c.get("/api/files").json()
    names = [e["name"] for e in d["entries"]]
    assert names == ["dir", "new.txt", "mid.txt", "old.txt"]  # newest first, dirs interleaved by mtime
    assert ".hidden" not in names and "x.part" not in names
    assert {e["name"]: e["type"] for e in d["entries"]}["dir"] == "dir"
    assert d["root"] == "share" and d["path"] == "" and d["upload_max_bytes"] == 4 * 1024 ** 3 and d["free_bytes"] > 0
    assert c.get("/api/files/download", params={"path": ".hidden"}).status_code == 404
    assert c.get("/api/files/download", params={"path": "x.part"}).status_code == 404


def test_listing_subdir(tmp_path):
    c = setup(tmp_path)
    (c.share / "sub").mkdir(); (c.share / "sub" / "a.bin").write_bytes(b"abc")
    d = c.get("/api/files", params={"path": "sub"}).json()
    assert d["path"] == "sub" and d["entries"][0]["size"] == 3
    assert c.get("/api/files", params={"path": "nope"}).status_code == 404
    assert c.get("/api/files", params={"path": "sub/a.bin"}).status_code == 404  # a file, not a folder


def test_path_traversal_rejected(tmp_path):
    c = setup(tmp_path)
    (tmp_path / "secret.txt").write_text("SECRET")
    for bad in ("..", "../secret.txt", "sub/../../secret.txt", "/etc/passwd", "a\x00b", "%2e%2e/secret.txt", "\\..\\x"):
        for route in ("/api/files", "/api/files/download"):
            r = c.get(route, params={"path": bad})
            assert r.status_code in (400, 404), (route, bad, r.status_code)
            assert "SECRET" not in r.text
    assert c.get("/api/files/download?path=..%2Fsecret.txt").status_code in (400, 404)
    assert c.get("/api/files/download?path=a%00b").status_code == 400


@POSIX_ONLY
def test_symlink_outside_root_hidden_and_refused(tmp_path):
    c = setup(tmp_path)
    outside = tmp_path / "outside"; outside.mkdir(); (outside / "s.txt").write_text("SECRET")
    os.symlink(outside / "s.txt", c.share / "link.txt")
    os.symlink(outside, c.share / "linkdir")
    (c.share / "ok.txt").write_text("fine")
    os.symlink(c.share / "ok.txt", c.share / "inner.txt")
    names = [e["name"] for e in c.get("/api/files").json()["entries"]]
    assert "link.txt" not in names and "linkdir" not in names and "ok.txt" in names and "inner.txt" in names
    assert c.get("/api/files/download", params={"path": "link.txt"}).status_code == 404
    assert c.get("/api/files", params={"path": "linkdir"}).status_code == 404
    assert c.get("/api/files/download", params={"path": "linkdir/s.txt"}).status_code == 404


def test_download_headers_and_range(tmp_path):
    c = setup(tmp_path)
    (c.share / "héllo wörld.txt").write_bytes(b"0123456789")
    r = c.get("/api/files/download", params={"path": "héllo wörld.txt"})
    assert r.status_code == 200 and r.content == b"0123456789" and r.headers["content-length"] == "10"
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment;") and "filename*=UTF-8''h%C3%A9llo%20w%C3%B6rld.txt" in cd
    assert r.headers["accept-ranges"] == "bytes"
    r = c.get("/api/files/download", params={"path": "héllo wörld.txt"}, headers={"Range": "bytes=4-"})
    assert r.status_code == 206 and r.content == b"456789" and r.headers["content-range"] == "bytes 4-9/10"
    assert c.get("/api/files/download", params={"path": ""}).status_code == 404  # directory


@POSIX_ONLY
def test_upload_happy_path(tmp_path):
    c = setup(tmp_path)
    r = up(c, "pic.jpg", b"x" * 1000)
    assert r.status_code == 200 and r.json() == {"saved_as": "pic.jpg", "size": 1000}
    dest = c.share / "From Phone"
    assert (dest / "pic.jpg").read_bytes() == b"x" * 1000
    assert oct(dest.stat().st_mode & 0o777) == "0o700" and not list(dest.glob("*.part"))
    assert [e["name"] for e in c.get("/api/files", params={"path": "From Phone"}).json()["entries"]] == ["pic.jpg"]


def test_upload_never_overwrites(tmp_path):
    c = setup(tmp_path)
    assert up(c, "a.txt", b"1").json()["saved_as"] == "a.txt"
    assert up(c, "a.txt", b"2").json()["saved_as"] == "a (1).txt"
    assert up(c, "a.txt", b"3").json()["saved_as"] == "a (2).txt"
    d = c.share / "From Phone"
    assert (d / "a.txt").read_bytes() == b"1" and (d / "a (1).txt").read_bytes() == b"2"


@pytest.mark.parametrize("raw,expect", [
    ("../../etc/passwd", "passwd"), ("..\\..\\win.ini", "win.ini"), (".bashrc", "bashrc"), ("...", "upload"),
    ("", "upload"), ("a\x00b.txt", "ab.txt"), ("a\nb\t.txt", "ab.txt"), ("x.part", "x_part"), ("/abs/path.txt", "path.txt"),
])
def test_filename_sanitisation(raw, expect):
    assert F.sanitize_name(raw) == expect


def test_long_filename_truncated_keeps_extension():
    n = F.sanitize_name("é" * 300 + ".jpg")
    assert len(n.encode()) <= 200 and n.endswith(".jpg")


def test_upload_filename_cannot_escape(tmp_path):
    c = setup(tmp_path)
    r = up(c, "../../escape.txt", b"x")
    assert r.status_code == 200 and r.json()["saved_as"] == "escape.txt"
    assert not (tmp_path / "escape.txt").exists() and (c.share / "From Phone" / "escape.txt").exists()


def test_size_limit_enforced_mid_stream_without_content_length(tmp_path):
    c = setup(tmp_path, upload_max_gb=0.00001)  # ~10 KB
    def gen():
        for _ in range(100): yield b"y" * 1000   # generator body => chunked, no Content-Length
    r = up(c, "big.bin", gen())
    assert r.status_code == 413
    d = c.share / "From Phone"
    assert not list(d.iterdir())  # no final file, no .part
    # declared-too-large is refused up front too
    assert up(c, "big2.bin", b"z" * 20000).status_code == 413
    assert up(c, "ok.bin", b"z" * 5000).status_code == 200


def test_free_space_floor(tmp_path, monkeypatch):
    c = setup(tmp_path, upload_min_free_gb=3)
    monkeypatch.setattr(F, "free_bytes", lambda p: 3 * 1024 ** 3 - 1)
    assert up(c, "n.bin", b"abc").status_code == 507
    # enough at start but dropping below the floor mid-stream
    state = {"free": 3 * 1024 ** 3 + 5000}
    monkeypatch.setattr(F, "free_bytes", lambda p: state["free"])
    def gen():
        for _ in range(10):
            yield b"q" * 1000; state["free"] -= 1000
    r = up(c, "m.bin", gen())
    assert r.status_code == 507
    assert not [p for p in (c.share / "From Phone").iterdir()]
    # declared length that would cross the floor is refused before reading
    monkeypatch.setattr(F, "free_bytes", lambda p: 3 * 1024 ** 3 + 100)
    assert up(c, "d.bin", b"k" * 1000).status_code == 507
    assert c.get("/api/files").json()["free_bytes"] == 3 * 1024 ** 3 + 100


def test_part_cleanup_on_error(tmp_path, monkeypatch):
    c = setup(tmp_path)
    def gen():
        yield b"abc"
        raise RuntimeError("client went away")
    with pytest.raises(Exception):
        up(c, "boom.bin", gen())
    d = c.share / "From Phone"
    assert not list(d.iterdir())
    # unit level: abort removes the .part
    u = F.Upload(c.env.settings, "u.bin"); u.open(); u.write(b"x")
    part = os.path.join(u.dir, u.part)  # .part name is relative to the upload dir fd
    assert os.path.exists(part); u.abort()
    assert not os.path.exists(part)


# ---- security rule -------------------------------------------------------------------------------------------------

def test_remote_upload_allowed_for_linked_device(tmp_path):
    c = setup(tmp_path)
    r = c.post("/api/files/upload", params={"name": "r.txt"}, content=b"remote", headers=c.bearer)  # no X-CCC-Token remotely
    assert r.status_code == 200 and (c.share / "From Phone" / "r.txt").read_bytes() == b"remote"
    assert c.get("/api/files", headers=c.bearer).status_code == 200


def test_remote_upload_denied_without_token_or_when_device_upload_off(tmp_path):
    c = setup(tmp_path)
    assert c.post("/api/files/upload", params={"name": "r.txt"}, content=b"x", headers=TS).status_code == 401      # identity alone is not enough
    bad = {**TS, "Authorization": "Bearer nope"}
    assert c.post("/api/files/upload", params={"name": "r.txt"}, content=b"x", headers=bad).status_code == 401
    off = {**TS, "Authorization": "Bearer " + link_device(c.env.settings, "No uploads", can_upload=False)}
    assert c.post("/api/files/upload", params={"name": "r.txt"}, content=b"x", headers=off).status_code == 403
    assert c.get("/api/files", headers=off).status_code == 200      # may still read
    assert not (c.share / "From Phone").exists() or not list((c.share / "From Phone").iterdir())


def test_remote_upload_funnel_and_origin_and_identity(tmp_path):
    c = setup(tmp_path)
    p = dict(params={"name": "r.txt"}, content=b"x")
    assert c.post("/api/files/upload", headers={**c.bearer, "tailscale-funnel-request": "?1"}, **p).status_code == 403
    assert c.post("/api/files/upload", headers={**c.bearer, "Origin": "https://evil.example"}, **p).status_code == 403
    assert c.post("/api/files/upload", headers={**c.bearer, "Origin": f"http://{REMOTE}"}, **p).status_code == 403
    no_id = {k: v for k, v in c.bearer.items() if k != "tailscale-user-login"}
    assert c.post("/api/files/upload", headers=no_id, **p).status_code == 403  # bearer but no tailnet identity
    assert not (c.share / "From Phone").exists()


def test_remote_other_writes_still_forbidden(tmp_path):
    c = setup(tmp_path)
    hdr = {**c.bearer, "X-CCC-Token": c.token}
    for m, path in [("post", "/api/alerts/1/dismiss"), ("put", "/api/settings"), ("delete", "/api/files/upload"),
                    ("put", "/api/files/upload"), ("patch", "/api/files/upload"), ("post", "/api/files/upload/x"),
                    ("post", "/api/files/download"), ("post", "/api/files"), ("post", "/api/pair/start"),
                    ("delete", "/api/devices/1"), ("patch", "/api/devices/1")]:
        r = c.request(m.upper(), path, headers=hdr, content=b"x")
        assert r.status_code == 403, (m, path)


def test_local_upload_requires_token_and_checks_origin(tmp_path):
    c = setup(tmp_path)
    r = c.post("/api/files/upload", params={"name": "l.txt"}, content=b"x")
    assert r.status_code == 403
    r = up(c, "l.txt", b"x", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = up(c, "l.txt", b"x", headers={"Origin": "http://127.0.0.1:8765"})
    assert r.status_code == 200
    assert up(c, "l2.txt", b"x").status_code == 200


def test_remote_never_sees_write_token_still(tmp_path):
    c = setup(tmp_path)
    (c.env.settings.frontend_dist / "index.html").write_text("<html><head></head><body>app</body></html>")
    assert c.token not in c.get("/", headers=c.bearer).text


# ---- review regressions (2026-12-01) -------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expect", [
    ("a b.txt", "ab.txt"), ("x. . .", "x"), ("report.pdf. ", "report.pdf"), ("‮txt.exe", "txt.exe"),
    ("é.txt", "é.txt"), ("a​b.txt", "ab.txt"), (" .", "upload"),
])
def test_filename_sanitisation_unicode_and_edges(raw, expect):
    assert F.sanitize_name(raw) == expect


def test_upload_without_hardlink_support_still_never_overwrites(tmp_path, monkeypatch):
    import errno
    c = setup(tmp_path)
    assert up(c, "a.txt", b"1").status_code == 200
    def nolink(*a, **k): raise PermissionError(errno.EPERM, "Operation not permitted")  # exFAT/FAT behaviour
    monkeypatch.setattr(os, "link", nolink)
    r = up(c, "a.txt", b"2")
    assert r.status_code == 200 and r.json()["saved_as"] == "a (1).txt"
    d = c.share / "From Phone"
    assert (d / "a.txt").read_bytes() == b"1" and (d / "a (1).txt").read_bytes() == b"2"
    assert sorted(p.name for p in d.iterdir()) == ["a (1).txt", "a.txt"]  # no .part / placeholder left


@POSIX_ONLY
def test_symlink_alias_to_hidden_dir_not_exposed(tmp_path):
    c = setup(tmp_path)
    (c.share / ".secret").mkdir(); (c.share / ".secret" / "k.txt").write_text("x")
    os.symlink(".secret", c.share / "alias"); os.symlink(".secret/k.txt", c.share / "k-link.txt")
    names = [e["name"] for e in c.get("/api/files").json()["entries"]]
    assert "alias" not in names and "k-link.txt" not in names
    assert c.get("/api/files", params={"path": "alias"}).status_code == 404
    assert c.get("/api/files/download", params={"path": "alias/k.txt"}).status_code == 404
    assert c.get("/api/files/download", params={"path": "k-link.txt"}).status_code == 404


def test_upload_folder_is_a_file_gives_clean_error(tmp_path):
    c = setup(tmp_path)
    (c.share / "From Phone").write_text("not a dir")
    r = up(c, "a.txt", b"x")
    assert r.status_code == 409 and (c.share / "From Phone").read_text() == "not a dir"


@POSIX_ONLY
def test_upload_folder_swapped_for_symlink_mid_upload_cannot_redirect(tmp_path):
    c = setup(tmp_path)
    outside = tmp_path / "outside"; outside.mkdir()
    u = F.Upload(c.env.settings, "s.txt"); u.open(); u.write(b"data")
    os.rename(c.share / "From Phone", c.share / "moved")
    os.symlink(outside, c.share / "From Phone")
    assert u.commit()[0] == "s.txt"
    assert (c.share / "moved" / "s.txt").read_bytes() == b"data" and not list(outside.iterdir())
    # a 'From Phone' symlink pointing outside the root is refused up front
    assert up(c, "t.txt", b"x").status_code == 403 and not list(outside.iterdir())


def test_concurrent_uploads_reserve_free_space(tmp_path, monkeypatch):
    c = setup(tmp_path, upload_min_free_gb=0)
    monkeypatch.setattr(F, "free_bytes", lambda p: 1500)  # 1500 bytes free, nothing actually written yet
    a = F.Upload(c.env.settings, "a.bin"); a.open(); a.check_declared(1000)
    b = F.Upload(c.env.settings, "b.bin"); b.open()
    with pytest.raises(F.FileError) as ei: b.check_declared(1000)  # 1000 + 1000 > 1500
    assert ei.value.status == 507
    b.abort(); a.abort()
    assert F.Upload._outstanding == {}  # reservations released
    c2 = F.Upload(c.env.settings, "c.bin"); c2.open(); c2.check_declared(1000); c2.write(b"z" * 10); c2.abort()
    assert not list((c.share / "From Phone").iterdir())


def test_client_disconnect_removes_part_quietly(tmp_path):
    import asyncio
    c = setup(tmp_path)
    msgs = [{"type": "http.request", "body": b"abc", "more_body": True}, {"type": "http.disconnect"}]
    async def receive(): return msgs.pop(0) if msgs else {"type": "http.disconnect"}
    sent = []
    async def send(m): sent.append(m)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/api/files/upload", "raw_path": b"/api/files/upload", "query_string": b"name=dc.bin", "root_path": "",
             "headers": [(b"host", b"127.0.0.1:8765"), (b"x-ccc-token", c.token.encode())],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8765)}
    asyncio.run(c.app(scope, receive, send))  # must not raise
    assert not list((c.share / "From Phone").iterdir())


def test_notify_escapes_markup(monkeypatch):
    import shutil, subprocess
    calls = []
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/notify-send")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: calls.append(args))
    _REAL_NOTIFY('<a href="http://x">pic</a> & .jpg')
    assert calls and "<a" not in calls[0][-1] and "&lt;a href=&quot;http://x&quot;&gt;" in calls[0][-1]
