import json
from ccc.parser import parse_line
from conftest import assistant, line, FIX


def kinds(b): return [k for k, _ in parse_line(b)]


def test_usage_fields_and_split():
    (k, d), = parse_line(line(assistant("m1", inp=100, out=50, cr=1000, cw5=200, cw1=100, cw_total=350, thinking=20)).encode())
    assert k == "usage"
    assert (d["input"], d["output"], d["cache_read"]) == (100, 50, 1000)
    assert (d["cache_write_5m"], d["cache_write_1h"], d["cache_write_other"]) == (200, 100, 50)  # other = total-5m-1h
    assert d["thinking"] == 20 and d["event_key"] == "m1"


def test_missing_usage_fields_default_zero():
    rec = assistant("m2", usage={"input_tokens": 7})
    (k, d), = parse_line(line(rec).encode())
    assert k == "usage" and d["input"] == 7 and d["output"] == 0 and d["cache_write_other"] == 0 and d["thinking"] == 0
    rec = assistant("m3", usage={"input_tokens": "garbage", "output_tokens": None, "cache_creation_input_tokens": 90})
    (k, d), = parse_line(line(rec).encode())
    assert d["input"] == 0 and d["cache_write_other"] == 90  # no 5m/1h split -> all "other"


def test_key_fallbacks():
    r = assistant("m4"); del r["message"]["id"]
    assert parse_line(line(r).encode())[0][1]["event_key"] == "req_m4"
    del r["requestId"]
    assert parse_line(line(r).encode())[0][1]["event_key"] == r["uuid"]


def test_synthetic_model_excluded_and_non_assistant_ignored():
    assert parse_line(line(assistant("m5", model="<synthetic>", inp=0, out=0)).encode()) == []
    assert parse_line(b'{"type":"user","message":{"usage":{"input_tokens":5}}}\n') == []


def test_malformed():
    assert kinds(b"not json\n") == ["malformed"]
    assert kinds(b'{"type":"assistant","message":{"usage": BROKEN}}\n') == ["malformed"]
    assert kinds(b'{"truncated": ') == ["malformed"]
    assert kinds(b"\n") == []
    assert kinds(b"[1,2]") == ["malformed"]


def test_content_never_returned():
    rec = assistant("m6"); rec["message"]["content"] = [{"type": "text", "text": "TOP-SECRET-PROMPT"}]
    out = parse_line(line(rec).encode())
    assert "TOP-SECRET" not in json.dumps(out)


def test_quota_limits_record():
    out = parse_line((FIX / "SYNTHETIC_quota_limit.jsonl").read_bytes().splitlines()[0])
    assert [k for k, _ in out] == ["limit"]  # synthetic model => no usage event
    d = out[0][1]
    assert d["limit_type"] == "five_hour" and d["resets_at"] == 1795355400 and d["status"] == "rejected"


def test_cost_state_and_title():
    (k, d), = parse_line(b'{"type":"cost-state","sessionId":"s","totalCostUSD":1.5,"modelUsage":{"m":{"inputTokens":3,"costUSD":1.5,"x":"no"}}}\n')
    assert k == "cost_state" and d["model_usage"]["m"] == {"inputTokens": 3, "costUSD": 1.5}
    (k, d), = parse_line(b'{"type":"ai-title","sessionId":"s","aiTitle":"Hello"}\n')
    assert k == "title" and d["title"] == "Hello"
