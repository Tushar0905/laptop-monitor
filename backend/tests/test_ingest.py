import json, os, shutil, sqlite3
import pytest
from ccc.ingest import safe_transcript_path, verify, rebuild_rollups, reprice, Ingestor
from conftest import POSIX_ONLY, assistant, line, write_lines, Env, FIX


def events(env): return env.scalar("SELECT COUNT(*) FROM usage_events")


def test_fixture_basic_session_end_to_end(env, fixtures_dir):
    shutil.copy(fixtures_dir / "SYNTHETIC_basic_session.jsonl", env.file("a.jsonl"))
    r = env.ing.scan()
    assert (r.inserted, r.duplicates, r.malformed) == (2, 1, 1)   # dup content block, 'this is not json'
    ev = env.ing.conn.execute("SELECT * FROM usage_events WHERE event_key='msg_syn_1'").fetchone()
    assert (ev["input"], ev["output"], ev["cache_read"], ev["cache_write_5m"], ev["cache_write_1h"], ev["thinking"]) == (100, 50, 1000, 200, 100, 20)
    assert ev["git_branch"] == "main" and ev["cc_version"] == "9.9.9"
    # dated suffix model kept verbatim but priced
    o = env.ing.conn.execute("SELECT * FROM usage_events WHERE event_key='msg_syn_2'").fetchone()
    assert o["model"] == "claude-opus-5-5-20251001" and o["cost_usd"] == pytest.approx((10 * 4 + 5 * 20) / 1e6)
    assert verify(env.ing.conn) == []
    # no prompt text anywhere in the DB
    raw = b"".join(l.encode() if isinstance(l, str) else bytes(l) for l in env.ing.conn.iterdump())
    assert b"SECRET" not in raw


def test_accounting_and_unknown_model(env):
    write_lines(env.file(), [
        assistant("m1", model="claude-sonnet-5-5", inp=1_000_000, out=100_000, cr=2_000_000, cw5=500_000, thinking=40_000),
        assistant("m2", model="claude-mystery-9", inp=10, out=10, ts="2026-11-20T10:05:00.000Z"),
    ])
    env.ing.scan()
    a = env.ing.conn.execute("SELECT * FROM usage_events WHERE event_key='m1'").fetchone()
    assert a["cost_usd"] == pytest.approx(4.45) and a["thinking"] == 40_000 and a["output"] == 100_000  # thinking is a subset
    u = env.ing.conn.execute("SELECT * FROM usage_events WHERE event_key='m2'").fetchone()
    assert u["cost_usd"] is None
    hr = env.ing.conn.execute("SELECT * FROM usage_hourly WHERE model='claude-mystery-9'").fetchone()
    assert hr["unpriced_requests"] == 1 and hr["cost_usd"] == 0
    assert env.scalar("SELECT unpriced_requests FROM sessions WHERE session_id='sess-1'") == 1
    assert env.scalar("SELECT family FROM models WHERE model_id='claude-mystery-9'") == "other"


def test_duplicate_content_blocks_counted_once(env):
    recs = [assistant("same", uuid=f"u{i}", ts=f"2026-11-20T10:00:0{i}.000Z", inp=100, out=10) for i in range(4)]
    write_lines(env.file(), recs)
    r = env.ing.scan()
    assert (r.inserted, r.duplicates) == (1, 3)
    assert env.scalar("SELECT input FROM sessions WHERE session_id='sess-1'") == 100
    assert env.scalar("SELECT requests FROM usage_hourly") == 1


def test_partial_trailing_line_then_completion(env):
    f = env.file()
    full = line(assistant("p2", ts="2026-11-20T10:01:00.000Z"))
    write_lines(f, [assistant("p1")])
    with open(f, "a") as fh: fh.write(full[:40])          # partial
    env.ing.ingest_file(f)
    assert events(env) == 1
    cp = env.ing.conn.execute("SELECT * FROM ingest_files").fetchone()
    assert cp["offset"] == len(line(assistant("p1")).encode()) and cp["malformed_lines"] == 0
    with open(f, "a") as fh: fh.write(full[40:])           # completion
    env.ing.ingest_file(f)
    assert events(env) == 2 and env.scalar("SELECT malformed_lines FROM ingest_files") == 0


def test_multiple_sessions_projects_and_display_path(env):
    write_lines(env.file("a.jsonl"), [assistant("a1", session="S1")])
    other = env.claude / "projects" / "-home-synthetic-other"
    write_lines(other / "b.jsonl", [assistant("b1", session="S2", cwd="/srv/synthetic/other", ts="2026-11-21T09:00:00.000Z")])
    env.ing.scan()
    assert env.scalar("SELECT COUNT(*) FROM sessions") == 2
    p = env.ing.conn.execute("SELECT * FROM projects WHERE id='-home-synthetic-other'").fetchone()
    assert p["name"] == "other" and p["display_path"] == "/srv/synthetic/other"
    assert env.scalar("SELECT project_id FROM usage_events WHERE session_id='S1'") == "-home-synthetic-proj"


def test_resumed_session_not_double_counted(env):
    recs = [assistant("r1", session="S"), assistant("r2", session="S", ts="2026-11-20T10:01:00.000Z")]
    write_lines(env.file("orig.jsonl"), recs)
    write_lines(env.file("resumed.jsonl"), recs + [assistant("r3", session="S", ts="2026-11-20T10:02:00.000Z")])
    r = env.ing.scan()
    assert r.inserted == 3 and r.duplicates == 2
    assert env.scalar("SELECT requests FROM sessions WHERE session_id='S'") == 3
    assert verify(env.ing.conn) == []


def test_subagent_files(env):
    write_lines(env.file("main.jsonl"), [assistant("x1", session="S")])
    write_lines(env.file("agent-abc.jsonl", sub="S/subagents"), [assistant("x2", session="S", agent="abc", side=True, model="claude-haiku-5-5",
                                                                           ts="2026-11-20T10:00:30.000Z")])
    env.ing.scan()
    s = env.ing.conn.execute("SELECT * FROM sessions WHERE session_id='S'").fetchone()
    assert s["requests"] == 2 and s["subagent_requests"] == 1
    e = env.ing.conn.execute("SELECT * FROM usage_events WHERE event_key='x2'").fetchone()
    assert e["agent_id"] == "abc" and e["is_sidechain"] == 1
    assert env.scalar("SELECT is_subagent FROM ingest_files WHERE path LIKE '%agent-abc%'") == 1
    # sidechain cwd never becomes the project's display path
    assert env.scalar("SELECT display_path FROM projects") == "/srv/synthetic/proj"


def test_model_switch_within_session(env):
    write_lines(env.file(), [assistant("s1", model="claude-opus-5-5"), assistant("s2", model="claude-haiku-5-5", ts="2026-11-20T10:01:00.000Z"),
                             assistant("s3", model="claude-opus-5-5", ts="2026-11-20T10:02:00.000Z")])
    env.ing.scan()
    assert json.loads(env.scalar("SELECT models_json FROM sessions")) == {"claude-opus-5-5": 2, "claude-haiku-5-5": 1}
    assert env.scalar("SELECT COUNT(DISTINCT model) FROM usage_hourly") == 2


def test_archived_history_retained_after_source_deleted(env):
    f = write_lines(env.file(), [assistant("g1"), assistant("g2", ts="2026-11-20T10:05:00.000Z")])
    env.ing.scan()
    f.unlink()
    env.ing.scan()
    assert events(env) == 2
    assert env.scalar("SELECT missing FROM ingest_files") == 1
    assert verify(env.ing.conn) == []


def test_malformed_lines_counted_and_skipped(env):
    write_lines(env.file(), [assistant("k1"), "garbage\n", '{"type":"assistant","message":{"usage": nope}}\n', assistant("k2", ts="2026-11-20T10:02:00.000Z")])
    r = env.ing.scan()
    assert (r.inserted, r.malformed) == (2, 2)
    assert env.scalar("SELECT malformed_lines FROM ingest_files") == 2


def test_incremental_append_reads_only_new(env):
    f = write_lines(env.file(), [assistant("i1")])
    env.ing.scan()
    off1 = env.scalar('SELECT "offset" FROM ingest_files')
    write_lines(f, [assistant("i2", ts="2026-11-20T10:01:00.000Z")], mode="a")
    r = env.ing.scan()
    assert r.inserted == 1 and r.duplicates == 0 and env.scalar('SELECT "offset" FROM ingest_files') > off1
    assert env.ing.scan().inserted == 0


def test_truncation_and_inode_change(env):
    f = write_lines(env.file(), [assistant("t1"), assistant("t2", ts="2026-11-20T10:01:00.000Z"), assistant("t3", ts="2026-11-20T10:02:00.000Z")])
    env.ing.scan()
    # truncate in place and write different, shorter content
    write_lines(f, [assistant("t1"), assistant("t4", ts="2026-11-20T10:03:00.000Z")])
    r = env.ing.scan()
    assert r.inserted == 1 and events(env) == 4 and verify(env.ing.conn) == []
    # replaced by new inode (rotation) with new content
    os.replace(write_lines(env.file("tmp.jsonl"), [assistant("t5", ts="2026-11-20T10:04:00.000Z")] * 1 + [assistant("t6", ts="2026-11-20T10:05:00.000Z")] * 1
                           + [assistant("t7", ts="2026-11-20T10:06:00.000Z")] * 1 + [assistant("t8", ts="2026-11-20T10:07:00.000Z")]), f)
    r = env.ing.scan()
    assert r.inserted == 4 and events(env) == 8 and verify(env.ing.conn) == []


def test_crash_mid_batch_rolls_back_and_recovers(env):
    f = write_lines(env.file(), [assistant(f"c{i}", ts=f"2026-11-20T10:0{i}:00.000Z") for i in range(5)])
    def boom(): raise RuntimeError("simulated crash before commit")
    env.ing._fault = boom
    r = env.ing.scan()
    assert r.error and events(env) == 0 and env.scalar("SELECT COUNT(*) FROM usage_hourly") == 0
    assert env.scalar('SELECT "offset" FROM ingest_files') == 0 and "simulated" in env.scalar("SELECT error FROM ingest_files")
    env.ing._fault = None
    assert env.ing.scan().inserted == 5            # retried on the next cycle (errored files are always retried)
    assert env.scalar("SELECT error FROM ingest_files") is None and verify(env.ing.conn) == []


def test_crash_between_batches_checkpoint_consistent(env):
    env.ing.batch_lines = 3
    write_lines(env.file(), [assistant(f"b{i}", ts=f"2026-11-20T10:0{i}:00.000Z") for i in range(8)])
    calls = {"n": 0}
    def second_boom():
        calls["n"] += 1
        if calls["n"] == 2: raise sqlite3.OperationalError("database or disk is full")   # ENOSPC-like
    env.ing._fault = second_boom
    r = env.ing.scan()
    assert r.error and events(env) == 3            # first batch committed, second rolled back
    cp = env.ing.conn.execute("SELECT * FROM ingest_files").fetchone()
    assert cp["offset"] == sum(len(line(assistant(f"b{i}", ts=f"2026-11-20T10:0{i}:00.000Z")).encode()) for i in range(3))
    assert verify(env.ing.conn) == []              # rollups agree with the committed prefix
    env.ing._fault = None
    assert env.ing.scan().inserted == 5 and events(env) == 8 and verify(env.ing.conn) == []


def test_rollup_matches_events_and_verify_detects_tampering(env):
    write_lines(env.file(), [assistant(f"v{i}", session=f"S{i % 3}", model=("claude-opus-5-5" if i % 2 else "claude-sonnet-5-5"),
                                       ts=f"2026-11-2{i % 3}T1{i % 5}:15:00.000Z", inp=i * 7, out=i, cr=i * 100, cw5=i * 3) for i in range(30)])
    env.ing.scan()
    assert verify(env.ing.conn) == []
    env.ing.conn.execute("UPDATE usage_hourly SET input=input+1 WHERE rowid=(SELECT MIN(rowid) FROM usage_hourly)")
    assert verify(env.ing.conn) != []
    rebuild_rollups(env.ing.conn)
    assert verify(env.ing.conn) == []


def test_usage_revision_adjusts_rollups(env):
    write_lines(env.file("a.jsonl"), [assistant("rev", out=10, inp=5)])
    write_lines(env.file("b.jsonl"), [assistant("rev", out=99, inp=5)])
    env.ing.scan()
    assert env.scalar("SELECT output FROM usage_events") == 99 and env.scalar("SELECT usage_revisions FROM usage_events") == 1
    assert env.scalar("SELECT requests FROM sessions") == 1 and verify(env.ing.conn) == []


def test_reprice_updates_costs_and_rollups(env):
    write_lines(env.file(), [assistant("rp", inp=1_000_000, out=0)])
    env.ing.scan()
    env.ing.conn.execute("UPDATE usage_events SET cost_usd=123.0")
    rebuild_rollups(env.ing.conn)
    assert reprice(env.ing.conn, env.pricing) == 1
    assert env.scalar("SELECT cost_usd FROM usage_events") == pytest.approx(2.0)
    assert env.scalar("SELECT cost_usd FROM sessions") == pytest.approx(2.0) and verify(env.ing.conn) == []


@POSIX_ONLY
def test_unreadable_file_records_error_and_others_continue(env):
    if os.geteuid() == 0: pytest.skip("root can read anything")
    bad = write_lines(env.file("bad.jsonl"), [assistant("bad1")])
    write_lines(env.file("good.jsonl"), [assistant("good1", session="G")])
    os.chmod(bad, 0)
    try:
        r = env.ing.scan()
        assert events(env) == 1 and r.error
        assert "PermissionError" in env.scalar("SELECT error FROM ingest_files WHERE path LIKE '%bad.jsonl'")
    finally:
        os.chmod(bad, 0o644)
    assert env.ing.scan().inserted == 1          # recovers once readable


@POSIX_ONLY
def test_path_outside_root_and_symlink_escape_rejected(env, tmp_path):
    outside = write_lines(tmp_path / "outside.jsonl", [assistant("o1")])
    assert safe_transcript_path(env.settings.projects_dir, outside) is None
    assert safe_transcript_path(env.settings.projects_dir, env.proj / ".." / ".." / ".." / "outside.jsonl") is None
    (env.proj / "link.jsonl").symlink_to(outside)
    assert safe_transcript_path(env.settings.projects_dir, env.proj / "link.jsonl") is None
    assert safe_transcript_path(env.settings.projects_dir, env.proj / "notes.txt") is None
    r = env.ing.ingest_file(outside)
    assert r.skipped and r.error and events(env) == 0
    assert env.ing.scan().inserted == 0 and events(env) == 0


def test_missing_claude_dir_does_not_crash(tmp_path):
    e = Env(tmp_path / "x")
    shutil.rmtree(e.claude)
    r = e.ing.scan()
    assert r.inserted == 0 and e.ing.discover() == []


def test_cost_state_latest_wins_and_titles_opt_in(env):
    f = write_lines(env.file(), [assistant("cs1"),
        '{"type":"cost-state","sessionId":"sess-1","totalCostUSD":2.0,"modelUsage":{"claude-sonnet-5-5":{"inputTokens":10,"costUSD":2.0}}}\n',
        '{"type":"cost-state","sessionId":"sess-1","totalCostUSD":1.0,"modelUsage":{}}\n',
        '{"type":"ai-title","sessionId":"sess-1","aiTitle":"Secret title"}\n'])
    env.ing.scan()
    assert env.scalar("SELECT total_cost_usd FROM cost_state") == 2.0     # lower (older) snapshot ignored
    assert env.scalar("SELECT title FROM sessions") is None               # titles are opt-in


def test_titles_collected_when_enabled(tmp_path):
    e = Env(tmp_path, collect_session_titles=True)
    write_lines(e.file(), [assistant("ti"), '{"type":"ai-title","sessionId":"sess-1","aiTitle":"My title"}\n'])
    e.ing.scan()
    assert e.scalar("SELECT title FROM sessions") == "My title"


def test_retention_prunes_events_but_keeps_rollups(tmp_path):
    import time
    e = Env(tmp_path, retention_days=30)
    now = time.time()
    ts = lambda d: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now - d * 86400))
    write_lines(e.file(), [assistant("old", ts=ts(2)), assistant("new", ts=ts(0.01))])
    e.ing.scan()
    e.ing.s.retention_days = 1  # tighten and prune
    e.ing.prune()
    assert e.scalar("SELECT COUNT(*) FROM usage_events") == 1
    assert e.scalar("SELECT SUM(requests) FROM usage_hourly") == 2       # rollups keep history
    assert e.scalar("SELECT requests FROM sessions") == 2 and verify(e.ing.conn) == []
