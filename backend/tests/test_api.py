import json, shutil
import httpx
import pytest
from fastapi.testclient import TestClient
from ccc.api import create_app
from ccc.ingest import verify
from ccc.queries import Queries
from conftest import POSIX_ONLY, assistant, write_lines, Env, FIX

BASE = "http://127.0.0.1:8765"
RNG = "from=2026-11-01&to=2026-11-30"


def make(env, admin_transport=None):
    app = create_app(env.settings, start_services=False, admin_transport=admin_transport)
    c = TestClient(app, base_url=BASE)
    c.token = env.settings.token_path.read_text().strip()
    c.svc = app.state.svc
    return c


@pytest.fixture
def populated(env):
    write_lines(env.file("a.jsonl"), [
        assistant("a1", session="S1", model="claude-sonnet-5-5", inp=1000, out=100, cr=5000, cw5=300, thinking=10, ts="2026-11-20T10:00:00.000Z"),
        assistant("a2", session="S1", model="claude-opus-5-5", inp=200, out=20, ts="2026-11-20T11:00:00.000Z"),
        assistant("a3", session="S2", model="claude-mystery-1", inp=5, out=5, ts="2026-11-21T09:00:00.000Z"),
    ])
    write_lines(env.file("agent-z.jsonl", sub="S1/subagents"), [assistant("a4", session="S1", agent="z", side=True, model="claude-haiku-5-5", ts="2026-11-20T11:30:00.000Z")])
    write_lines(env.file("a.jsonl"), ['{"type":"cost-state","sessionId":"S1","totalCostUSD":1.0,"modelUsage":{"claude-sonnet-5-5":{"inputTokens":1000,"outputTokens":100,"cacheReadInputTokens":5000,"cacheCreationInputTokens":300,"costUSD":0.0}}}\n'], mode="a")
    c = make(env)
    c.svc.ing.scan()
    return c


# ---------------------------------------------------------------- every documented endpoint
GET_ENDPOINTS = {
    "/api/health": {"status", "version", "db_path", "backfill", "last_ingest_at", "last_event_at", "watcher", "sources"},
    f"/api/overview?{RNG}": {"range", "previous_range", "totals", "previous_totals", "sparklines", "active_sessions", "today", "top_model", "limits_summary"},
    f"/api/timeseries?{RNG}&bucket=day&group=model": {"bucket", "series"},
    f"/api/models?{RNG}": None, f"/api/projects?{RNG}": None, f"/api/projects/-home-synthetic-proj?{RNG}": {"daily", "weekly", "sessions_list"},
    f"/api/sessions?{RNG}": {"total", "page", "items"}, "/api/sessions/S1": {"per_model", "timeline", "subagents", "cost_state", "reconciliation", "files"},
    f"/api/events?{RNG}": {"total", "items"}, "/api/live": {"active_sessions", "recent_events"},
    "/api/limits": {"windows", "limit_events", "api_rate_limits", "remaining_tokens", "per_model_quota", "statusline_configured", "setup_instructions"},
    f"/api/analytics?{RNG}": {"peak_hours", "peak_days", "avg_daily", "avg_per_session", "most_used_model", "top_project", "growth_pct", "projected_month", "heatmap"},
    "/api/drilldown?level=year&key=2026": {"children", "totals"}, "/api/drilldown?level=month&key=2026-11": {"children"},
    "/api/drilldown?level=day&key=2026-11-20": {"children"}, "/api/drilldown?level=session&key=S1": {"children"},
    f"/api/cost?{RNG}": {"by_model", "by_project", "by_session", "daily", "cache_savings", "cost_per_request", "model_comparison"},
    "/api/reconciliation": {"items", "unattributed_totals"}, "/api/search?q=S1": {"sessions", "projects", "models", "dates"},
    "/api/alerts": None, "/api/alerts?status=active": None, "/api/settings": {"settings", "alert_rules"}, "/api/pricing": {"current", "versions"},
    f"/api/export?kind=events&format=csv&{RNG}": None, f"/api/export?kind=sessions&format=json&{RNG}": None, f"/api/export?kind=daily&format=csv&{RNG}": None,
}


@pytest.mark.parametrize("path", list(GET_ENDPOINTS))
def test_every_endpoint_returns_documented_shape(populated, path):
    r = populated.get(path)
    assert r.status_code == 200, r.text
    keys = GET_ENDPOINTS[path]
    if keys: assert keys <= set(r.json())
    elif "export" not in path: assert isinstance(r.json(), list)


def test_values_overview_models_sessions(populated):
    o = populated.get(f"/api/overview?{RNG}").json()
    t = o["totals"]
    assert t["requests"] == 4 and t["input"] == 1000 + 200 + 5 + 10 and t["cache_read"] == 5000 and t["cache_write"] == 300
    assert t["total"] == t["input"] + t["output"] + t["cache_read"] + t["cache_write"] and t["unpriced_requests"] == 1 and t["sessions"] == 2
    assert len(o["sparklines"]["total"]) == 24 and o["top_model"]["model"] == "claude-sonnet-5-5"
    ms = {m["model"]: m for m in populated.get(f"/api/models?{RNG}").json()}
    assert ms["claude-mystery-1"]["priced"] is False and ms["claude-mystery-1"]["cost_usd"] is None
    assert ms["claude-sonnet-5-5"]["family"] == "sonnet" and abs(sum(m["share_pct"] for m in ms.values()) - 100) < 0.1
    s = populated.get(f"/api/sessions?{RNG}&sort=total").json()
    assert s["total"] == 2 and s["items"][0]["session_id"] == "S1" and s["items"][0]["subagent_requests"] == 1
    d = populated.get("/api/sessions/S1").json()
    assert len(d["timeline"]) == 3 and d["subagents"][0]["agent_id"] == "z" and "content" not in json.dumps(d)
    assert populated.get("/api/sessions/nope").status_code == 404
    assert populated.get(f"/api/sessions?{RNG}&model=claude-opus-5-5").json()["total"] == 1
    assert populated.get(f"/api/sessions?{RNG}&q=zzz").json()["total"] == 0
    assert populated.get("/api/overview?from=2026-11-05&to=2026-11-01").status_code == 400
    assert populated.get("/api/timeseries?bucket=year").status_code == 400
    assert populated.get(f"/api/overview?{RNG}&tz=Not/AZone").status_code == 400
    assert populated.get("/api/nonexistent").status_code == 404


def test_reconciliation_values(env):
    shutil.copy(FIX / "SYNTHETIC_cost_state.jsonl", env.file("r.jsonl"))
    c = make(env); c.svc.ing.scan()
    items = {i["model"]: i for i in c.get("/api/reconciliation").json()["items"]}
    s = items["claude-sonnet-5-5"]
    assert s["tokens_match"] and s["transcript"]["cost_usd"] == pytest.approx(4.45) and abs(s["cost_diff_usd"]) < 0.01
    h = items["claude-haiku-5-5"]
    assert h["unattributed"]["input"] == 5_000_000 and not h["tokens_match"] and h["transcript"]["requests"] == 0


# ---------------------------------------------------------------- timezone bucketing
def tz_env(tmp_path, tz):
    e = Env(tmp_path, tz=tz)
    # 23:59:59 IST on the 20th == 18:29:59Z ; 00:00:00 IST on the 21st == 18:30:00Z
    write_lines(e.file(), [assistant("d1", ts="2026-11-20T18:29:59.000Z", inp=1), assistant("d2", ts="2026-11-20T18:30:00.000Z", inp=10),
                           assistant("d3", ts="2026-11-20T00:00:00.000Z", inp=100)])
    e.ing.scan()
    return e


def daily(e, tz):
    from zoneinfo import ZoneInfo
    z = ZoneInfo(tz)
    from ccc.queries import resolve_range
    t0, t1 = resolve_range("2026-11-19", "2026-11-21", z)
    r = Queries(e.ing.conn, e.settings, e.pricing).timeseries(t0, t1, "day", "none", "tokens", None, None, z)
    return {p["t"]: p["input"] for p in r["series"][0]["points"]}, z


def test_timezone_bucketing_kolkata_vs_utc(tmp_path):
    e = tz_env(tmp_path, "Asia/Kolkata")
    pts, z = daily(e, "Asia/Kolkata")
    from datetime import datetime
    ms = lambda y, m, d: int(datetime(y, m, d, tzinfo=z).timestamp() * 1000)
    assert pts[ms(2026, 11, 20)] == 101       # d3 (05:30 IST) + d1 (23:59:59 IST)
    assert pts[ms(2026, 11, 21)] == 10        # d2 crosses local midnight
    assert pts[ms(2026, 11, 19)] == 0 and len(pts) == 3        # zero-filled, 3 local days
    pts_u, zu = daily(e, "UTC")
    mu = lambda d: int(datetime(2026, 11, d, tzinfo=zu).timestamp() * 1000)
    assert pts_u[mu(20)] == 111 and pts_u[mu(21)] == 0


def test_timezone_param_on_api_and_week_month_buckets(tmp_path):
    e = tz_env(tmp_path, "UTC"); c = make(e)
    k = c.get(f"/api/timeseries?from=2026-11-19&to=2026-11-21&bucket=day&tz=Asia/Kolkata").json()
    totals = [p["input"] for p in k["series"][0]["points"]]
    assert totals == [0, 101, 10]
    u = c.get(f"/api/timeseries?from=2026-11-19&to=2026-11-21&bucket=day&tz=UTC").json()
    assert [p["input"] for p in u["series"][0]["points"]] == [0, 111, 0]
    w = c.get("/api/timeseries?from=2026-11-16&to=2026-11-22&bucket=week&tz=UTC").json()["series"][0]["points"]
    assert len(w) == 1 and w[0]["input"] == 111          # Mon 16 Nov week
    m = c.get("/api/timeseries?from=2026-10-01&to=2026-11-30&bucket=month&tz=UTC").json()["series"][0]["points"]
    assert [p["input"] for p in m] == [0, 111]


# ---------------------------------------------------------------- graceful degradation
def test_missing_claude_dir_health_unavailable_no_crash(tmp_path):
    e = Env(tmp_path / "e"); shutil.rmtree(e.claude)
    c = make(e)
    h = c.get("/api/health").json()
    src = {s["id"]: s for s in h["sources"]}
    # no ~/.claude/projects: the optional Claude module is simply off (not a health problem) and its sources are hidden
    assert h["status"] == "ok" and h["modules"] == {"claude": False}
    assert "transcripts" not in src and "live_sessions" not in src and src["admin_api"]["status"] == "not_configured"
    assert c.get("/api/modules").json()["claude"] is False
    for p in ("/api/overview", "/api/models", "/api/projects", "/api/sessions", "/api/limits", "/api/live", "/api/analytics", "/api/cost", "/api/reconciliation"):
        assert c.get(p).status_code == 200, p
    assert c.get("/api/overview").json()["totals"]["requests"] == 0


@POSIX_ONLY
def test_unreadable_file_surfaces_in_health(env):
    import os
    if os.geteuid() == 0: pytest.skip("root")
    bad = write_lines(env.file("bad.jsonl"), [assistant("x")]); write_lines(env.file("ok.jsonl"), [assistant("y", session="Y")])
    os.chmod(bad, 0)
    try:
        c = make(env); c.svc.ing.scan(); c.svc.alerts.evaluate()
        src = {s["id"]: s for s in c.get("/api/health").json()["sources"]}
        assert src["transcripts"]["status"] == "error" and "1 file" in src["transcripts"]["detail"]
        assert c.get("/api/overview?from=2020-01-01&to=2030-01-01").json()["totals"]["requests"] == 1
        assert any(a["rule"] == "ingest_error" for a in c.get("/api/alerts").json())
    finally:
        os.chmod(bad, 0o644)


def test_admin_error_in_health_and_key_not_exposed(env):
    KEY = "sk-ant-admin-ZZZ-secret"
    c = make(env, admin_transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})))
    c.svc.admin._key = KEY
    c.svc.admin.refresh()
    r = c.get("/api/health")
    adm = {s["id"]: s for s in r.json()["sources"]}["admin_api"]
    assert adm["status"] == "error" and KEY not in r.text and KEY not in c.get("/api/admin-usage").text and KEY not in c.get("/api/settings").text


# ---------------------------------------------------------------- security
def test_bad_host_rejected(populated):
    for host in ("evil.example.com", "127.0.0.1:9999", "localhost", "127.0.0.1.evil.com:8765"):
        assert populated.get("/api/health", headers={"host": host}).status_code in (400, 403), host
    assert populated.get("/api/health", headers={"host": "localhost:8765"}).status_code == 200
    assert populated.get("/", headers={"host": "evil.com"}).status_code in (400, 403)


def test_post_requires_token_and_origin(populated):
    p = populated
    p.svc.alerts._create("t", "info", "x", {}, "k1")
    aid = p.get("/api/alerts").json()[0]["id"]
    assert p.post(f"/api/alerts/{aid}/dismiss").status_code == 403
    assert p.post(f"/api/alerts/{aid}/dismiss", headers={"X-CCC-Token": "wrong"}).status_code == 403
    assert p.put("/api/settings", json={"timezone": "UTC"}).status_code == 403
    assert p.post(f"/api/alerts/{aid}/dismiss", headers={"X-CCC-Token": p.token, "Origin": "http://evil.com"}).status_code == 403
    ok = p.post(f"/api/alerts/{aid}/dismiss", headers={"X-CCC-Token": p.token, "Origin": BASE})
    assert ok.status_code == 200 and p.get("/api/alerts?status=dismissed").json()[0]["id"] == aid
    assert p.post("/api/alerts/99999/dismiss", headers={"X-CCC-Token": p.token}).status_code == 404


def test_snooze_and_settings_validation(populated):
    p = populated; h = {"X-CCC-Token": p.token}
    p.svc.alerts._create("t", "info", "x", {}, "k2")
    aid = p.get("/api/alerts").json()[0]["id"]
    assert p.post(f"/api/alerts/{aid}/snooze", json={"minutes": 0}, headers=h).status_code == 400
    assert p.post(f"/api/alerts/{aid}/snooze", json={"minutes": 30}, headers=h).status_code == 200
    a = p.get("/api/alerts?status=snoozed").json()[0]
    assert a["snoozed_until"] > a["created_at"]
    assert p.put("/api/settings", json={"settings": {"port": "x"}}, headers=h).status_code == 400
    assert p.put("/api/settings", json={"settings": {"timezone": "Mars/Base"}}, headers=h).status_code == 400
    assert p.put("/api/settings", json={"settings": {"bogus": 1}}, headers=h).status_code == 400
    r = p.put("/api/settings", json={"settings": {"spike_multiplier": 4.5, "port": 9001},
                                     "alert_rules": [{"rule": "cost_spike", "enabled": False}]}, headers=h)
    assert r.status_code == 200 and r.json()["restart_required"] == ["port"] and r.json()["settings"]["spike_multiplier"] == 4.5
    assert {x["rule"]: x["enabled"] for x in r.json()["alert_rules"]}["cost_spike"] is False


def test_static_serving_token_injection_and_traversal(env):
    c = make(env)
    r = c.get("/")
    assert r.status_code == 200 and "frontend has not been built" in r.text and f'content="{c.token}"' in r.text
    dist = env.settings.frontend_dist; (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><head><title>x</title></head><body>app</body></html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (env.tmp / "secret.txt").write_text("TOP SECRET OUTSIDE ROOT")
    r = c.get("/some/spa/route")
    assert r.status_code == 200 and "app</body>" in r.text and f'<meta name="ccc-token" content="{c.token}">' in r.text
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/assets/missing.js").status_code == 404
    for evil in ("/..%2f..%2fsecret.txt", "/%2e%2e/%2e%2e/secret.txt", "/assets/..%2f..%2f..%2fsecret.txt", "/..%2f..%2f..%2f..%2fetc/passwd"):
        t = c.get(evil)
        assert "TOP SECRET" not in t.text and "root:" not in t.text, evil
    assert "TOP SECRET" not in c.get("/../secret.txt").text


@POSIX_ONLY
def test_token_file_permissions(env):
    c = make(env)
    assert oct(env.settings.token_path.stat().st_mode & 0o777) == "0o600"


def test_verify_via_cli_and_export_csv_injection(populated, env, capsys):
    from ccc import cli
    assert cli.cmd_verify(env.settings, []) == 0
    populated.svc.ing.conn.execute("UPDATE usage_hourly SET requests=requests+5")
    assert cli.cmd_verify(env.settings, []) == 1
    assert "VERIFY FAILED" in capsys.readouterr().out
    r = populated.get(f"/api/export?kind=events&format=csv&{RNG}")
    assert r.headers["content-disposition"].startswith("attachment") and r.text.splitlines()[0].startswith("timestamp,")
    assert len(r.text.splitlines()) == 5
