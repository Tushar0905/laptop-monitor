import json, logging, os, subprocess, sys, time
import httpx
import pytest
from ccc import limits as L
from ccc.admin_api import AdminApi
from ccc.alerts import AlertEngine
from ccc.config import REPO_ROOT
from ccc.db import connect
from conftest import POSIX_ONLY, assistant, write_lines, FIX, Env


def snap(conn, ts, window, pct, resets, sid="s"):
    rec = {"captured_at_ms": ts, "session_id": sid, "rate_limits": {window: {"used_percentage": pct, "resets_at": resets}}}
    L._ingest_snapshot(conn, (json.dumps(rec) + "\n").encode())


def test_snapshot_current_expired_unavailable(env):
    c = env.ing.conn
    now = int(time.time() * 1000)
    snap(c, now - 1000, "five_hour", 23.5, now / 1000 + 3600)       # current
    snap(c, now - 5000, "seven_day", 41, now / 1000 - 10)           # reset already -> expired
    lim = {w["window"]: w for w in L.get_limits(c, env.settings, now)["windows"]}
    assert lim["five_hour"]["status"] == "current" and lim["five_hour"]["used_pct"] == 23.5 and lim["five_hour"]["accuracy"] == "actual"
    assert lim["seven_day"]["status"] == "expired" and lim["seven_day"]["accuracy"] == "unavailable"
    assert lim["spend_limit"]["status"] == "unavailable" and lim["spend_limit"]["used_pct"] is None
    full = L.get_limits(c, env.settings, now)
    assert full["remaining_tokens"]["status"] == "unavailable" and full["per_model_quota"]["status"] == "unavailable"
    assert full["statusline_configured"] is True and "ccc-statusline" in full["setup_instructions"]


def test_latest_snapshot_in_future_window_wins(env):
    c = env.ing.conn; now = int(time.time() * 1000)
    snap(c, now - 9000, "five_hour", 10, now / 1000 + 100)
    snap(c, now - 1000, "five_hour", 30, now / 1000 + 100)
    assert L.get_limits(c, env.settings, now)["windows"][0]["used_pct"] == 30


def test_unavailable_when_nothing_captured(env):
    lim = L.get_limits(env.ing.conn, env.settings)
    assert all(w["status"] == "unavailable" for w in lim["windows"]) and lim["statusline_configured"] is False


def test_statusline_file_ingest_is_incremental(env):
    sd = env.settings.statusline_dir; sd.mkdir(parents=True)
    (sd / "2026-11-20.jsonl").write_text((FIX / "SYNTHETIC_statusline.jsonl").read_text())
    assert L.ingest_statusline(env.ing.conn, sd) == 2
    assert L.ingest_statusline(env.ing.conn, sd) == 0
    assert env.scalar("SELECT COUNT(*) FROM limit_snapshots") == 2


def test_quota_limits_event_ingested_and_alerted(env, fixtures_dir):
    (env.proj / "q.jsonl").write_text((fixtures_dir / "SYNTHETIC_quota_limit.jsonl").read_text())
    env.ing.scan()
    r = env.ing.conn.execute("SELECT * FROM limit_events").fetchone()
    assert (r["limit_type"], r["resets_at"], r["status"], r["overage_status"]) == ("five_hour", 1795355400, "rejected", "rejected")
    assert env.scalar("SELECT COUNT(*) FROM usage_events") == 0       # synthetic message is not usage
    eng = AlertEngine(env.settings, env.ing.conn)
    assert eng.evaluate(now_ms=r["ts_ms"] + 1000) == 1
    assert eng.evaluate(now_ms=r["ts_ms"] + 2000) == 0                # deduplicated
    assert env.scalar("SELECT rule FROM alerts") == "limit_hit"


def test_threshold_alert_highest_crossed_only(env):
    c = env.ing.conn; now = int(time.time() * 1000)
    snap(c, now - 10, "five_hour", 92, now / 1000 + 600)
    eng = AlertEngine(env.settings, c)
    assert eng.evaluate(now) == 1
    a = c.execute("SELECT * FROM alerts").fetchone()
    assert json.loads(a["detail_json"])["threshold"] == 90 and a["severity"] == "critical"


@POSIX_ONLY
def test_statusline_script(tmp_path):
    script = REPO_ROOT / "scripts" / "ccc-statusline"
    assert os.access(script, os.X_OK)
    env = {**os.environ, "CCC_DATA_DIR": str(tmp_path)}
    payload = {"session_id": "s1", "model": {"id": "claude-sonnet-5-5"}, "prompt": "SECRET PROMPT", "cost": {"total_cost_usd": 1.2},
               "rate_limits": {"five_hour": {"used_percentage": 23.4, "resets_at": 1}, "seven_day": {"used_percentage": 41, "resets_at": 2}}}
    r = subprocess.run([sys.executable, str(script)], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert r.returncode == 0 and r.stdout.strip() == "5h 23% · 7d 41%"
    f = next((tmp_path / "statusline").glob("*.jsonl"))
    assert oct(f.stat().st_mode & 0o777) == "0o600" and oct(f.parent.stat().st_mode & 0o777) == "0o700"
    rec = json.loads(f.read_text())
    assert set(rec) == {"captured_at_ms", "session_id", "model_id", "rate_limits", "cost"} and "SECRET" not in f.read_text()
    for bad in ("", "not json", "[1]", '{"rate_limits": 5}'):
        assert subprocess.run([sys.executable, str(script)], input=bad, capture_output=True, text=True, env=env).returncode == 0
    r = subprocess.run([sys.executable, str(script)], input="{}", capture_output=True, text=True, env={**env, "CCC_STATUSLINE_CHAIN": "echo chained"})
    assert r.stdout.strip() == "chained"


def test_admin_not_configured_without_key():
    a = AdminApi(lambda: None, key=None)
    assert a.source()["status"] == "not_configured" and a.refresh()["status"] == "not_configured"


def test_admin_invalid_credentials_status_error_key_never_logged(env, caplog):
    KEY = "sk-ant-admin-SUPER-SECRET-KEY-123"
    seen = {}
    def handler(req: httpx.Request):
        seen["key"] = req.headers.get("x-api-key")
        return httpx.Response(401, json={"error": {"type": "authentication_error", "message": "invalid x-api-key"}})
    caplog.set_level(logging.DEBUG)
    a = AdminApi(lambda: connect(env.settings.db_path), key=KEY, transport=httpx.MockTransport(handler))
    res = a.refresh()
    assert seen["key"] == KEY                      # key is only ever sent in the header
    assert res["status"] == "error" and "401" in res["detail"]
    assert KEY not in json.dumps(a.source()) and KEY not in caplog.text and KEY not in str(res)


def test_admin_success_and_network_error(env):
    ok = AdminApi(lambda: connect(env.settings.db_path), key="k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})))
    assert ok.refresh()["status"] == "ok" and ok.source()["status"] == "ok"
    def boom(req): raise httpx.ConnectError("no route", request=req)
    bad = AdminApi(lambda: connect(env.settings.db_path), key="k", transport=httpx.MockTransport(boom))
    assert bad.refresh()["status"] == "error" and "ConnectError" in bad.source()["detail"]
