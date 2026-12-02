"""Pure line parsing. No I/O. message.content is never read or kept."""
from __future__ import annotations
import json
from datetime import datetime, timezone

SYNTHETIC = "<synthetic>"
_KEYS = (b'"usage"', b'"quotaLimits"', b'"cost-state"', b'"ai-title"')


def _i(v) -> int:
    try:
        if isinstance(v, bool): return 0
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def parse_ts(v) -> int | None:
    if v is None: return None
    if isinstance(v, (int, float)): return int(v if v > 1e11 else v * 1000)
    try:
        s = str(v)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return None


def parse_line(line: bytes) -> list[tuple[str, dict | None]]:
    """Return a list of (kind, data). kinds: malformed|usage|limit|cost_state|title. [] = ignore."""
    s = line.strip()
    if not s: return []
    if not (s.startswith(b"{") and s.endswith(b"}")):
        return [("malformed", None)]
    if not any(k in s for k in _KEYS):
        return []
    try:
        rec = json.loads(s)
    except ValueError:
        return [("malformed", None)]
    if not isinstance(rec, dict):
        return [("malformed", None)]
    out: list[tuple[str, dict | None]] = []
    ts = parse_ts(rec.get("timestamp"))
    sid = rec.get("sessionId")
    typ = rec.get("type")

    q = rec.get("quotaLimits")
    if isinstance(q, dict):
        key = rec.get("uuid") or rec.get("requestId") or f"{ts}:{q.get('rateLimitType')}"
        out.append(("limit", {"event_key": str(key), "ts_ms": ts, "limit_type": q.get("rateLimitType"),
                              "resets_at": q.get("resetsAt"), "status": q.get("status"),
                              "overage_status": q.get("overageStatus"), "session_id": sid}))

    if typ == "assistant":
        msg = rec.get("message")
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if isinstance(usage, dict) and msg.get("model") != SYNTHETIC:
            key = msg.get("id") or rec.get("requestId") or rec.get("uuid")
            if key is None or ts is None:
                out.append(("malformed", None))
            else:
                cc = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
                w5, w1 = _i(cc.get("ephemeral_5m_input_tokens")), _i(cc.get("ephemeral_1h_input_tokens"))
                tot = _i(usage.get("cache_creation_input_tokens"))
                det = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
                stu = usage.get("server_tool_use") if isinstance(usage.get("server_tool_use"), dict) else {}
                agent = rec.get("agentId")
                out.append(("usage", {
                    "event_key": str(key), "ts_ms": ts, "session_id": sid, "agent_id": agent,
                    "is_sidechain": 1 if (rec.get("isSidechain") or agent) else 0,
                    "cwd": rec.get("cwd"), "git_branch": rec.get("gitBranch"), "cc_version": rec.get("version"),
                    "model": msg.get("model") or "unknown",
                    "input": _i(usage.get("input_tokens")), "output": _i(usage.get("output_tokens")),
                    "cache_read": _i(usage.get("cache_read_input_tokens")),
                    "cache_write_5m": w5, "cache_write_1h": w1, "cache_write_other": max(0, tot - w5 - w1),
                    "thinking": _i(det.get("thinking_tokens")),
                    "web_search": _i(stu.get("web_search_requests")), "web_fetch": _i(stu.get("web_fetch_requests")),
                    "speed": usage.get("speed") or "standard", "inference_geo": usage.get("inference_geo"),
                    "service_tier": usage.get("service_tier")}))
    elif typ == "cost-state" and sid:
        mu = rec.get("modelUsage") if isinstance(rec.get("modelUsage"), dict) else {}
        clean = {}
        for m, d in mu.items():
            if isinstance(d, dict):
                clean[m] = {k: v for k, v in d.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        try: total = float(rec.get("totalCostUSD") or 0)
        except (TypeError, ValueError): total = 0.0
        out.append(("cost_state", {"session_id": sid, "ts_ms": ts, "total_cost_usd": total, "model_usage": clean}))
    elif typ == "ai-title" and sid and isinstance(rec.get("aiTitle"), str):
        out.append(("title", {"session_id": sid, "title": rec["aiTitle"][:200]}))
    return out
