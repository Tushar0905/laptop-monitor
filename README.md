# Laptop Monitor

**See your laptop's health, network and files from your phone, privately: a local dashboard on the laptop, a small Android app, and your own Tailscale network in between. No account, no cloud, no telemetry.**

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![CI](https://github.com/Tushar0905/laptop-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/Tushar0905/laptop-monitor/actions/workflows/ci.yml)

> No screenshots are included in the repository yet. Nothing here is mocked up; the sections below describe what the code does.

> ## What has and has not been tested
> - **Linux:** the agent's test suite runs on Linux (378 passed, 1 skipped when last run for this
>   release). Real collectors (`/proc`, `/sys`) are exercised there.
> - **Windows and macOS:** the collectors, service installers and installers are **unit-tested with fakes**.
>   The CI workflow runs the agent's tests on `windows-latest` and `macos-latest`, but the project has not
>   been run on real Windows or macOS hardware by its author. Some readings (for example temperatures) are
>   often unavailable on those systems and are shown as "not available", never faked.
> - **Android app:** the pure-Kotlin core (parsing, alert logic, linking rules) has JVM tests. The UI is not
>   covered by automated tests. `docs/FILE_SHARING.md` records that a successful file upload *from the app* had not
>   yet been observed (the upload route itself was verified with `curl`).

## Contents

[Features](#features) · [Privacy](#privacy) · [Install](#install) · [Getting the most out of it](#getting-the-most-out-of-it) ·
[Troubleshooting](#troubleshooting--faq) · [Build from source](#build-from-source) · [Roadmap](#roadmap) · [Contributing](#contributing) · [License](#license)

---

## Features

**Laptop dashboard** (web UI, served only on `127.0.0.1`)
- Pages: Overview, **Laptop Overview, CPU, Thermals, Memory, Storage, GPU, Network, Processes**, Analytics,
  **Alerts**, **Phones**, Settings, plus an optional Claude Code usage module (below).
- 1-second live CPU / memory / network / disk I/O, with history kept as per-minute and per-hour min/avg/max
  (defaults: minutes for 14 days, hours for 365 days; raw 1-second samples are never written to disk).
- Processes list with categories. Command lines are **redacted** (sensitive flags, URL credentials, token
  query parameters, known key prefixes). There is deliberately **no** kill/renice feature.
- Storage capacity per mount, battery, temperatures and thermal throttling, NVIDIA GPU stats (via
  `nvidia-smi` when the driver is loaded). Anything the OS does not expose is labelled "not available".
- **Network page:** Wi-Fi link, devices on your LAN, this laptop's traffic, and an **optional** data-plan
  tracker (cap, alert level, billing day; off by default).
- **Alerts** with sustained-window rules, per-episode notifications, 30-minute cool-down and auto-resolve.
  Rules include `cpu_high`, `ram_high`, `swap_high`, `storage_high`, `cpu_temp_high`, `gpu_temp_high`,
  `cpu_throttling`, `gpu_mem_high`, `net_high`, `battery_low`; each can be switched off and tuned in Settings.
  Optional desktop notifications (`desktop_notifications`, off by default).
- Runs as a per-user background service: systemd **user** unit (Linux), LaunchAgent (macOS), per-user
  `HKCU ... Run` entry (Windows). **No administrator rights or sudo.**

**Optional Claude Code usage module.** If `~/.claude/projects` exists on the laptop, extra pages read the
Claude Code transcripts **read-only** and show token use, estimated cost (from list prices, labelled as estimates),
models, projects, sessions, live sessions and usage limits (limits need an opt-in status-line capture,
`scripts/ccc-statusline`). Message content is never read or stored. Hidden entirely if the folder is absent.
Details and accuracy classes: `docs/DATA_SOURCES.md`.

**Android app** (Kotlin, framework only; link one or more laptops)
- Tabs: **Laptop**, **Network**, **Files**.
- **Background alerts** from a foreground service, once each with hysteresis, prefixed with the laptop's
  name: laptop offline for 3 minutes / back online, CPU temperature >= 92 C, memory >= 92 %, a non-removable
  disk under 2 GB free, battery <= 20 % unplugged, Claude 5-hour limit >= 90 % (if the Claude module is on),
  stale metrics, new warning/critical alerts from the laptop, home internet down, a new device on the Wi-Fi,
  and the data cap (if you set one on the laptop).
- **Files (phone <-> laptop):** browse the laptop's share folder (default `~/Downloads`) and tap to download
  into the phone's `Download/Laptop/`; send files to the laptop with the button or the Android share sheet
  entry **"Send to laptop"** (always asks for confirmation first). Uploads land in `<share folder>/From Phone/`.
- **Network tab** also shows this phone's own Wi-Fi signal and per-app data usage (optional "Usage access").
- Several laptops, each with its own revocable token.

**Security model (summary):** the agent never listens beyond loopback; the phone reaches it through
`tailscale serve` on your own tailnet (never Funnel) and must present a per-phone bearer token. Over the
tailnet the only writes are the pairing exchange and file upload; there is no delete, rename or overwrite.
See `docs/FILE_SHARING.md` and `SECURITY.md`.

---

## Privacy

- **No server of ours, no accounts, no telemetry.** Data moves only between your laptop and your phone over
  your own Tailscale network (WireGuard-encrypted).
- **On the laptop:** metrics are stored in a local SQLite file under your user data folder
  (Linux `~/.local/share/laptop-monitor`, macOS `~/Library/Application Support/Laptop Monitor`,
  Windows `%APPDATA%\Laptop Monitor`); a local-only token lives alongside it, and settings are kept in your user config folder (Linux `~/.config/laptop-monitor`). The agent stores only
  a **hash** of each phone's device token.
- **On the phone:** the laptop list and tokens are stored in app-private storage, tokens encrypted with an
  Android Keystore key. No backup or device-to-device transfer of app data. Only `*.ts.net` addresses are
  accepted, and requests never follow redirects or use a proxy.
- **Claude module:** reads transcripts read-only; never message content; never `history.jsonl`, `paste-cache`
  or credentials; no network calls (the optional Admin API connector is off unless you set an env variable yourself).

**Android permissions and why**

| Permission | Why |
|---|---|
| `INTERNET`, `ACCESS_WIFI_STATE` | Talk to your laptop over Tailscale; show this phone's Wi-Fi link on the Network tab |
| `POST_NOTIFICATIONS` | Alerts and transfer progress |
| `FOREGROUND_SERVICE` (+ `SPECIAL_USE`, `DATA_SYNC`), `WAKE_LOCK` | Background monitoring service; long file transfers that survive leaving the app |
| `RECEIVE_BOOT_COMPLETED` | Restart monitoring after reboot / app update |
| `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` | Lets you ask Android not to restrict background checks (needs your confirmation) |
| `PACKAGE_USAGE_STATS` | Optional "Usage access", for per-app data usage on the Network tab |
| `QUERY_ALL_PACKAGES` | Show app names in that data-usage list (the manifest notes a Play Store build would need a different approach) |

No camera permission is requested: you scan the pairing QR with the phone's normal camera app.

---

## Install

You need the **laptop agent** (steps 1-5) and, for phone access, the **Android app** (steps 6-8).
Phone access is optional: the dashboard works on the laptop alone.

### 1. Install Tailscale (only for phone access)
Install the official Tailscale app on **both** the laptop and the phone and sign in to the **same account**:
https://tailscale.com/download . Optional but recommended: enable HTTPS certificates for your tailnet in the
Tailscale admin console (DNS page); without them Laptop Monitor falls back to plain HTTP *inside* the tailnet,
which is still WireGuard-encrypted.

### 2. Get the code
```bash
git clone https://github.com/Tushar0905/laptop-monitor.git
cd laptop-monitor
```

### 3. Build the dashboard (once)
The web UI is built from source and is not stored in git (a release archive, if you use one, already contains it
and you can skip this step). Needs Node.js 20+.
```bash
scripts/build-frontend.sh      # Linux / macOS
# or, on any OS:
cd frontend && npm ci && npm run build && cd ..
```

### 4. Run the installer for your OS
Needs **Python 3.11 or newer** (on Debian/Ubuntu also `python3-venv`). No sudo or administrator rights; everything goes
under your user folder and the installer is safe to re-run to upgrade.

**Linux / macOS**
```bash
./install/install.sh
```
**Windows (PowerShell)**
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install\install.ps1
```
The installer creates a virtualenv, installs the dependencies (needs internet for `pip`), installs a `ccc` command (`~/.local/bin/ccc`, which you may need to add to `PATH`; on Windows a `ccc.cmd` shim), registers and starts the background service, and, if Tailscale
is installed and signed in, runs `ccc remote on` for you. Options: `--no-service`, `--no-remote`, `--uninstall`,
`--uninstall --purge` (also deletes data); on Windows `-NoService`, `-NoRemote`, `-Uninstall`, `-Purge`.

### 5. Open the dashboard
Open **http://127.0.0.1:8765/** (or run `ccc url`). If Tailscale was not ready during install, sign in to it and run
`ccc remote on`; `ccc remote status` shows what is published.

### 6. Get the Android app
Download the APK from **https://batinfotech.dpdns.org/apps/laptop-monitor** (APKs are served there, not from GitHub).
Compare the SHA-256 shown on that page with your download (`sha256sum file.apk`, macOS `shasum -a 256`, PowerShell
`Get-FileHash`). Allow **Install unknown apps** for your browser or file manager (Settings -> Apps -> that app), open the APK
and install. Allow notifications when asked.

### 7. Link the phone by QR
1. On the laptop dashboard open **Phones -> Link a phone** (or run `ccc pair` for a code, link and terminal QR).
2. Scan the QR with the phone's camera app. It opens the `laptopmonitor://pair?...` link in the Laptop Monitor app.
3. Confirm "Link this laptop?". The app swaps the one-time code (valid **10 minutes**, single use) for its own device token.

Fallback: paste the link into the app, or type the laptop address plus the 8-character code. Link several laptops
the same way.

### 8. Allow background alerts
For reliable alerts, allow notifications and, when the app asks, unrestricted battery use. Even then, Android
limits checks while the phone sleeps to roughly every 10-15 minutes.

**Uninstall:** `./install/install.sh --uninstall` (add `--purge` to delete data). On the phone, **Unlink** the laptop and
also remove the phone on the laptop's **Phones** page to cut its access for good.

---

## Getting the most out of it

- **Tune alerts on the laptop:** Settings -> *Alert rules*. Defaults: CPU >= 90 % for 5 min, RAM >= 85 % for 2 min,
  swap >= 80 % for 5 min, storage use >= 85 %, CPU >= 95 C for 3 min, battery <= 15 %. Lower a threshold if
  you want earlier warnings; turn a noisy rule off. Rules fire only when the sampling window is at least 80 % covered.
- **Name your laptops** (`laptop_name` setting) before linking several: phone alerts are prefixed with the laptop's name
  so you can tell them apart. Link each laptop separately; unlink the ones you stop using.
- **Move files without cables:** in the app's **Files** tab download anything from the laptop's share folder, or use
  the share sheet's **Send to laptop** from Gallery, a chat app, etc. Change the folder with the `share_dir` setting.
  Uploads never overwrite (they become `name (1).ext`), are limited per file (`upload_max_gb`, default 4) and are
  refused when free space would drop under `upload_min_free_gb` (default 3).
- **Control who can upload:** the **Phones** page has a per-phone upload switch (default on). Remove a lost phone there
  to revoke its token instantly.
- **Watch your data plan (optional):** set a cap, alert level and billing day in Settings -> *Data plan* and the Network
  page, the app and alerts will track this laptop's usage against it. Per-device usage of *other* devices is only known by
  your router, and the app says so.
- **Find a runaway process:** Processes shows CPU/RAM per process with history of the top consumers; Thermals and CPU
  show whether the laptop is throttling.
- **Claude Code users:** capture rate limits by chaining `scripts/ccc-statusline` as your status line (it keeps only
  rate-limit, model, session id and cost; set `CCC_STATUSLINE_CHAIN` to keep an existing status line). The usage-limits
  page and the phone's 90 % alert then work.
- **Keep it quiet when you want:** `ccc stop` and `ccc start` control the service; `ccc status` and `ccc logs` help
  when something looks off.

---

## Troubleshooting / FAQ

**"Invalid or expired pairing code".** Codes live 10 minutes and work once. Generate a new one (Phones -> Link a phone,
or `ccc pair`). After 5 wrong attempts pairing is locked for 10 minutes (a local action on the laptop lifts the lock).

**The phone cannot reach the laptop.** Check, in order: Tailscale is **on** and connected on the phone (the app
only accepts `*.ts.net` addresses); the laptop is awake and Tailscale is running on it; the agent runs (`ccc status`);
remote access is published (`ccc remote status`, or `ccc remote on` again). If your tailnet has no HTTPS certificates,
`remote on` takes a while to time out and then uses HTTP inside the tailnet; that is expected.

**`ccc remote on` says Tailscale is missing or not signed in.** Install it from https://tailscale.com/download and sign
in, then run it again. The command looks for the `tailscale` CLI on `PATH` and in the standard macOS/Windows install folders.

**"Unlinked on the laptop".** The laptop removed this phone (or its data was reset). Link it again from the Phones page.

**Dashboard page is empty.** The frontend was not built before installing. Run step 3, then re-run the installer.

**No alerts while the phone is idle.** Android restricts background work; allow unrestricted battery use for the
app. Even then checks can be ~10-15 minutes apart while the phone sleeps.

**An upload fails.** The app shows the reason: laptop offline; uploads disabled for this phone (403, see the Phones page);
not enough free space on the laptop (507); file larger than `upload_max_gb` (413).

**A download stopped part-way.** Resume is deliberately not implemented; a cut download starts again.

**Temperatures, GPU or battery details are missing.** They depend on the OS and hardware: macOS/Windows often
expose no temperatures without admin rights, NVIDIA metrics need the driver loaded, and SMART disk health is intentionally
not queried. These show "not available" rather than a made-up value.

**Installer cannot create a virtualenv.** On Debian/Ubuntu install `python3-venv`. The installer needs Python 3.11+; set
`PYTHON=/path/to/python3` to choose one.

**Is anything reachable from the internet?** No. The agent binds to `127.0.0.1`; `tailscale serve` shares it with your
tailnet only; Tailscale Funnel requests are refused.

---

## Build from source

**Backend and tests** (Python 3.11+)
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q                          # run from the repo root
PYTHONPATH=backend .venv/bin/python -m ccc.cli serve   # run from the checkout (127.0.0.1:8765)
```
(`./ccc test` runs the same suite.) Use scratch `CCC_DATA_DIR` / `CCC_CONFIG_DIR` while developing.

**Frontend** (Node.js 20)
```bash
cd frontend && npm ci && npm run build && npm test
```

**Android app** (Kotlin, framework only, **no Gradle**). Needs a Java runtime, an Android SDK with build-tools 34.0.0 and
android-34 (`ANDROID_HOME`), and a `TOOLCHAIN` folder (default `~/.toolchain`) containing `kotlinc/` (the Kotlin
command-line compiler) and an `r8-*.jar`.
```bash
cd android
tools/run-tests.sh           # JVM tests of the pure core (set LM_LIVE_URL=http://127.0.0.1:8765 to also parse a live agent)
./build.sh                   # debug APK -> android/deliverables/LaptopMonitor-<version>-debug.apk
./build.sh release           # optional: needs your own key from tools/make-release-keystore.sh
```
Debug builds use an auto-generated, git-ignored debug key. Release signing reads `android/keystore/release.properties`
(git-ignored); **back up** a key you create, since updates must be signed with the same one. The app's package id and
version are in `android/app/version.properties`.

**CI** (`.github/workflows/ci.yml`): backend tests plus a start-the-server smoke test on Ubuntu, Windows and macOS;
frontend type-check, build and vitest; installer syntax checks (`bash -n`, shellcheck, PowerShell parse). The Android
build is not in CI.

**Project layout**
```
backend/ccc/            agent: api, ingest/watcher, sysmon, netmon, alerts, pairing, files, remote (Tailscale), cli
backend/ccc/platform/   one interface, linux.py / windows.py / macos.py
backend/ccc/migrations/ SQLite migrations
backend/tests/          pytest suite (SYNTHETIC_ fixtures)
frontend/               React + TypeScript + Vite + Tailwind dashboard
android/                Android app (app/src/main/kotlin/.../core is the pure, JVM-tested logic)
install/                install.sh, install.ps1
scripts/                build-frontend.sh, ccc-statusline (opt-in Claude Code status line capture)
ccc                     command wrapper (Linux/macOS): start|stop|status|logs|url|pair|remote|test|...
docs/                   ARCHITECTURE.md, DATA_SOURCES.md, FILE_SHARING.md, PLAN.md
```
Commands: `ccc start|stop|restart|status|logs|url|pair|remote on|off|status|install-service|uninstall-service|version`;
Claude module: `ccc ingest|verify|reprice|backup|export`.

---

## Roadmap

`docs/PLAN.md` lists phases 1-3 (platform layer and pairing, Android app, Windows/macOS support and CI) as built and phase 4
(README, privacy policy, release notes, release assets) as the documentation step. Beyond that, the docs mention only:
file sharing has no delete/rename/sync by design, resume of interrupted downloads is intentionally skipped, and
the `/m` web page may later get a read-only download list. There is no further dated roadmap.

## Contributing

Issues and pull requests are welcome; please read [`CONTRIBUTING.md`](CONTRIBUTING.md). Report vulnerabilities privately as
described in [`SECURITY.md`](SECURITY.md).

## License

[MIT](LICENSE), Copyright (c) 2026 Tushar Bhatia.

---

Made by BAT Infotech, https://batinfotech.dpdns.org
