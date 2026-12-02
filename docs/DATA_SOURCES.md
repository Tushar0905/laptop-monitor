# Data Sources — Audit Results

Audit date: **2026-11-22**. Claude Code **2.1.330**, account type **claude.ai subscription (OAuth)**.
Everything below was verified against real local files or official documentation; nothing was assumed.

| # | Source | Status | Used for | Accuracy class |
|---|--------|--------|----------|----------------|
| 1 | `~/.claude/projects/<proj>/<session>.jsonl` transcripts | **Available** | Per-request token usage, model, session, project, time | **Actual** (as reported by the API in each response) |
| 2 | `~/.claude/projects/<proj>/<session>/subagents/agent-*.jsonl` | **Available** | Sub-agent requests (same schema, `agentId` set) | **Actual** |
| 3 | `cost-state` records inside transcripts | **Available** (snapshots) | Claude Code's own per-session × per-model totals, incl. background requests | **Actual totals, may be stale** (snapshot) |
| 4 | Assistant records with `quotaLimits` (HTTP 429) | **Available when a limit is hit** | Limit-hit events: limit type (`five_hour`…), `resetsAt`, overage status | **Actual** |
| 5 | Claude Code status line stdin `rate_limits` | **Opt-in** (user must configure statusLine) | 5-hour %, 7-day %, spend-limit %, reset times | **Actual** (official, documented) |
| 6 | `~/.claude/sessions/<pid>.json` | **Available** | Which Claude Code processes are live right now | **Actual** |
| 7 | `~/.claude/stats-cache.json` | Available but **stale** (last computed 2026-11-14) | Not used for metrics | — |
| 8 | Anthropic Admin API usage/cost reports | **Not configured** (needs Admin API key; subscription accounts do not have one) | Optional: billed API usage for API-key users | **Actual billed** (when configured) |
| 9 | Official pricing page | Fetched 2026-11-22 → `backend/ccc/data/pricing.json` | Cost *estimates* | **Estimate** |
| 10 | OAuth "usage" endpoint used by `/usage` | **Deliberately not used** | — | — |
| 11 | `~/.claude/history.jsonl`, `paste-cache`, `file-history` | **Deliberately not read** (contain prompt text) | — | — |
| 12 | `~/.claude/telemetry/` | Empty in the audited setup | — | — |

## 1–2. Transcript JSONL (primary source)

One JSON object per line. Relevant record types observed (counts from the audited setup): `assistant` (7449), `user`, `attachment`, `api-request`, `cost-state`, `ai-title`, `system`, plus ~15 bookkeeping types.

`assistant` record fields used:

```
timestamp            ISO-8601 UTC, e.g. "2026-11-16T07:16:18.926Z"
sessionId            session UUID (sub-agent files carry the PARENT session id)
agentId              present only for sub-agent records
isSidechain          bool
cwd, gitBranch, version, entrypoint
requestId            "req_…"
message.id           "msg_…"   ← dedup key
message.model        e.g. "claude-sonnet-5-5", or "<synthetic>" for locally generated messages
message.usage:
  input_tokens                       uncached input
  cache_creation_input_tokens        total cache writes
  cache_creation.ephemeral_5m_input_tokens / ephemeral_1h_input_tokens   write split by TTL
  cache_read_input_tokens
  output_tokens                      INCLUDES thinking tokens
  output_tokens_details.thinking_tokens   subset of output_tokens (verified)
  server_tool_use.web_search_requests / web_fetch_requests
  service_tier, speed ("standard"|"fast"), inference_geo ("global"|"us")
quotaLimits, apiErrorStatus, apiError   only on error records (see §4)
```

### Verified quirks

* **Duplication within a file:** Claude Code writes one `assistant` record *per content block* of a response, each carrying the **identical** `usage` object. In the audited data 7449 assistant records = **3503 unique responses** (3946 duplicates, 0 with differing usage). Summing records naively would roughly double every number. **Dedup key = `message.id`** (fallback `requestId`, then record `uuid`).
* **No cross-file duplication observed** (0 message ids appear in two files), but dedup is global anyway, so a resumed/copied session can never double count.
* **`<synthetic>` model:** locally generated messages (e.g. "You've hit your 5-hour limit"), all-zero usage. Excluded from token metrics; used for limit events.
* **Partial last line:** a file being written can end mid-line (1 such line observed). Only `\n`-terminated lines are consumed.
* **Model switches** happen inside one session (e.g. Opus main loop + Haiku/Sonnet sub-agents); every event carries its own model.

### What transcripts do NOT contain (hidden limitation)

Claude Code makes **background requests that are never written to a transcript** — e.g. Haiku calls for web-fetch summarisation, titles and classifiers, and some side queries. Reconciliation against Claude Code's own `cost-state` totals on this machine:

| Session | Model | cost-state input | transcript input | cost-state $ | transcript-derived $ |
|---|---|---|---|---|---|
| 8d35e4c5 | haiku-5-5 | 2,030,947 | 126 | 1.22 | 0.44 |
| 8d35e4c5 | sonnet-5-5 | 1,722 | 1,722 | **46.01** | **46.01** |
| 8d35e4c5 | opus-5-5 | 3,988 | 446 | 36.94 | 36.28 |
| e46c6d0c | opus-5-5 | 274 | 274 | **18.68** | **18.68** |

Where token counts match, our pricing engine reproduces Claude Code's own dollar figure **to the cent** — this validates `backend/ccc/data/pricing.json`. The gap (mostly Haiku input) is shown in the dashboard as **"unattributed background usage"** and is never merged into per-request totals.

## 3. `cost-state` records

Written periodically into the transcript: `totalCostUSD`, `modelUsage{model:{inputTokens,outputTokens,thinkingTokens,cacheReadInputTokens,cacheCreationInputTokens,cacheCreationEphemeral5m/1hInputTokens,webSearchRequests,costUSD}}`, durations, lines added/removed. These are **snapshots**: the last one in a file can predate later requests (observed: transcript > cost-state for session 348e7c30). We keep the latest snapshot per session and report reconciliation as `max(0, cost_state − transcript)` per model. `costUSD` is computed by Claude Code at list price — it is an *API-equivalent estimate*, not a bill.

## 4. Limit-hit events (`quotaLimits`)

When a subscription limit is hit the transcript records an API error with:

```json
"quotaLimits": {"status":"rejected","resetsAt":1794867600,"rateLimitType":"five_hour",
                "overageStatus":"rejected","overageDisabledReason":"org_level_disabled",
                "isUsingOverage":false,"upgradePaths":[...]}
"apiErrorStatus": 429, "apiError": "usage_limit_reached"
```

20 such records existed in the audited data. These prove *when* a limit was hit and *when it reset*; they do not give a percentage.

## 5. Status line `rate_limits` (the only official live utilisation source)

Documented at <https://code.claude.com/docs/en/statusline>. Claude Code pipes a JSON object to the configured status-line command after each response. Verbatim from the docs:

> `rate_limits`: appears only for claude.ai Pro, Max, and Ultra subscribers, or behind a Claude apps gateway that sets a spend limit for you. Even then, it appears only after the first API response in the session. Each window (`five_hour`, `seven_day`, `spend_limit`) may be independently absent, and Claude Code drops a window once its `resets_at` time passes.

Fields: `five_hour.used_percentage` (0–100), `five_hour.resets_at` (Unix seconds), same for `seven_day`; `spend_limit.{used_percentage,resets_at,used_usd,limit_usd,period}`.

**Limits are percentages only.** The docs describe them as a seat-based window "shared across all models". There is **no** official token quota, **no** remaining-token figure and **no** per-model quota. The dashboard shows percentages and reset times exactly as reported and never converts them into token counts.

Capturing this requires a status-line command, i.e. a change to `~/.claude/settings.json`. This tool never edits Claude Code configuration; `scripts/ccc-statusline` is provided and the user opts in manually (see README). Without it, the Usage Limits page says **"Not available — status line capture not configured"**.

## 6. Live session registry `~/.claude/sessions/<pid>.json`

Fields read: `pid, sessionId, cwd, status (busy|idle), updatedAt (ms), kind, name, version`. A session is "active" if the pid is alive (`kill(pid,0)`). The `.key` files next to them and `messagingSocketPath` are never read or displayed.

## 8. Anthropic Admin API (optional)

`GET /v1/organizations/usage_report/messages` and `/v1/organizations/cost_report` (legacy, raw HTTP) or `/v1/organizations/analytics/{usage,cost}` (beta header `analytics-usage-cost-2026-08-24`). They need an **Admin API key** (`sk-ant-admin…`), which only Console (API) organisations have. They report API-key usage, **not** Claude Code subscription usage — the two are never combined. The connector is off unless `CCC_ANTHROPIC_ADMIN_KEY` is set in the environment; the key is never written to disk or logs. **Untested against the live API (no admin key was available).**

## 10. Things deliberately not used

* **OAuth usage endpoint** (what `/usage` calls): undocumented, and would require reading `~/.claude/.credentials.json`. Reading credentials violates the read-only/no-secrets rule.
* **Response headers** `anthropic-ratelimit-unified-*`: Claude Code does not persist them; intercepting traffic would interfere with sessions.
* **Prompt-bearing files**: `history.jsonl`, `paste-cache/`, `file-history/`, message `content`. Never parsed.

## Pricing (source 9)

Fetched from <https://platform.claude.com/docs/en/about-claude/pricing> on 2026-11-22 and stored in `backend/ccc/data/pricing.json` with that date. Rules applied: 5m cache write = 1.25× input, 1h = 2×; cache read per model (0.025× Fable 5.1/5.2, 0.05× Opus 5.5/Sonnet 5.5, 0.1× others); Haiku 5.5 long-context tier when a request's input+cache-read+cache-write > 100,000; `speed:"fast"` uses fast rates; `inference_geo:"us"` ×1.1; web search $10/1000. Unknown models → cost shown as "unpriced", never guessed.

---

# Addendum 2026-11-23 — Fable and laptop sources

## Fable (audited 2026-11-23)

| Looked for | Result |
|---|---|
| `fable` CLI on PATH | **Not installed** |
| Fable desktop app / `~/.fable*`, `~/.config/fable*`, `~/.local/share/fable*` | **None** |
| Running Fable processes | **None** (process categoriser still watches for one) |
| Fable models in Claude Code transcripts | **Yes — `claude-fable-5-2`**, 443 transcript records → 120+ unique responses at audit time |

Fable in the audited setup is a Claude model family served **through Claude Code**, so its usage is read from exactly the same
transcripts, with the same accuracy class (**Actual**, per-response API usage, deduplicated by `message.id`). The dashboard
splits by model family: *Fable* = model ids containing `fable`; *Claude* = everything else (Opus, Sonnet, Haiku, …).
API filter: `provider=claude|fable`; `/api/providers` returns both totals side by side.

- **Credits / quota / reset periods for Fable:** not exposed anywhere locally. The only official limit source
  (status-line `rate_limits`, §5) is documented as a window *shared across all models*, so there is no Fable-specific
  balance. The UI says "not exposed" — it never derives a balance from token counts.
- **Cost:** API list-price estimate from `backend/ccc/data/pricing.json` (Fable 5.2 entry, cache-read 0.025×), same caveat as Claude.
- **Model switching:** every request carries its own model id, so switches inside a session are visible per event.

## Laptop sources (all read-only, no root)

| Metric | Source | Cadence | Notes |
|---|---|---|---|
| CPU total / per-core / user/system/iowait / freq / load | psutil (`/proc/stat`, `/proc/loadavg`, cpufreq sysfs) | 1 s | |
| CPU temperatures | psutil → `/sys/class/hwmon` (coretemp, acpitz, nvme, pch, wifi) | 2 s (5 s when no dashboard open) | |
| Thermal throttling | `/sys/devices/system/cpu/cpu*/thermal_throttle/*_count` | 10 s | shown as events/s (counters are cumulative since boot) |
| RAM / swap | psutil (`/proc/meminfo`); used = total − available | 1 s | |
| Memory/CPU/IO pressure | `/proc/pressure/*` (PSI avg10) | 1 s | |
| Network | psutil (`/proc/net/dev`) byte counters → rates | 1 s | totals exclude lo/docker/br-/veth; no packet capture |
| Disk I/O | psutil (`/proc/diskstats`) per physical disk | 1 s | |
| Filesystem capacity | `statvfs` in a guarded thread (2 s timeout) | 10 s; removable drives 60 s | a timed-out mount is skipped for 10 min |
| Block devices | `/sys/block/*` (size, model, removable, USB path) | 10 s | **SMART health: not queried** (needs root; invasive on failing disks) |
| GPU — NVIDIA | `nvidia-smi` **only when the `nvidia` kernel driver is bound** | 3 s | Without the driver bound → every NVIDIA metric is N/A with that reason |
| GPU — Intel integrated | `/sys/class/drm/card*/gt_*_freq_mhz` | 3 s | busy % needs perf/root → N/A |
| Battery | `/sys/class/power_supply/BAT*` (charge/energy, voltage, current) | 10 s | health = full ÷ design; firmware reports cycle_count 0 → shown as unsupported |
| System info | DMI (`/sys/class/dmi/id`, non-root fields), `/etc/os-release`, `/proc/cpuinfo`, uname | start | RAM module/slot/speed needs root dmidecode → N/A |
| Processes | `/proc/<pid>/stat` (+ `stat()` for owner, `cmdline` once per process, `/proc/<pid>/io` for own processes) | 2 s (5 s idle) | ~25 ms per scan for a few hundred processes; command lines redacted |
