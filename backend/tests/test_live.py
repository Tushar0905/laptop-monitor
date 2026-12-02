import json, os, socket, threading, time
import httpx, pytest, uvicorn
from ccc.api import create_app
from ccc.live import LiveSessions
from conftest import assistant, line, write_lines, Env


def test_live_registry_only_alive_pids_and_never_key_files(env):
    sd = env.claude / "sessions"
    (sd / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": "SS", "cwd": "/srv/synthetic/proj", "status": "busy", "updatedAt": 5, "messagingSocketPath": "/x"}))
    (sd / "999999999.json").write_text(json.dumps({"sessionId": "dead", "cwd": "/x"}))
    (sd / f"{os.getpid()}.deadbeef.key").write_text("TOPSECRETKEY")
    (sd / "garbage.json").write_text("{")
    got = LiveSessions(env.settings).scan()
    assert [g["session_id"] for g in got] == ["SS"] and got[0]["project_name"] == "proj" and "TOPSECRET" not in json.dumps(got)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture
def server(tmp_path):
    port = free_port()
    e = Env(tmp_path, port=port, sweep_interval=30.0, live_poll=1.0)
    write_lines(e.file(), [assistant("seed1", ts="2026-11-20T10:00:00.000Z")])
    app = create_app(e.settings, start_services=True)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=2))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/api/health", timeout=1).json()["backfill"]["done"]: break
        except Exception: pass
        time.sleep(0.1)
    yield e, base, app
    srv.should_exit = True; t.join(timeout=10)


def test_sse_usage_event_within_3s_of_append(server):
    e, base, app = server
    got, ready = [], threading.Event()
    def reader():
        with httpx.stream("GET", base + "/api/stream", timeout=20) as r:
            for ln in r.iter_lines():
                got.append((time.time(), ln))
                if ln.startswith(":"): ready.set()
                if ln.startswith("event: usage") or time.time() > deadline[0]: pass
                if ln.startswith("data:") and "claude-haiku-5-5" in ln: return  # usage event payload (system events also stream now)
    deadline = [time.time() + 15]
    th = threading.Thread(target=reader, daemon=True); th.start()
    assert ready.wait(5)
    time.sleep(0.3)
    t_append = time.time()
    write_lines(e.file(), [assistant("live1", ts="2026-11-20T10:05:00.000Z", inp=42, model="claude-haiku-5-5")], mode="a")
    ev_time = None
    while time.time() - t_append < 3.0:
        for ts, ln in list(got):
            if ln.startswith("event: usage"): ev_time = ts
        if ev_time: break
        time.sleep(0.05)
    assert ev_time is not None and ev_time - t_append <= 3.0, f"no usage SSE within 3s: {got}"
    data = next(l for _, l in got if l.startswith("data:") and "claude-haiku-5-5" in l)
    assert json.loads(data[5:])["count"] == 1
    # and the dashboard data reflects it
    ov = httpx.get(base + "/api/overview?from=2026-11-01&to=2026-11-30").json()
    assert ov["totals"]["requests"] == 2
    assert httpx.get(base + "/api/health").json()["watcher"]["mode"] in ("inotify", "poll")


def test_new_file_and_sweep_picks_up_without_events(server):
    e, base, app = server
    app.state.svc.watcher.s.sweep_interval = 0.5
    write_lines(e.file("late.jsonl"), [assistant("late1", session="L", ts="2026-11-20T12:00:00.000Z")])
    for _ in range(60):
        if httpx.get(base + "/api/overview?from=2026-11-01&to=2026-11-30").json()["totals"]["requests"] == 2: break
        time.sleep(0.1)
    else:
        pytest.fail("new file not ingested")
