# Laptop Monitor — design plan (2026-12-01)

Open-source (MIT) and free. The Android app is distributed from https://batinfotech.dpdns.org/apps/laptop-monitor.

## Product
- **Laptop agent** (Linux, Windows, macOS): local dashboard (web UI) + metrics + alerts + network + file sharing.
  Binds 127.0.0.1 only. Remote access only through the user's own Tailscale (`tailscale serve`, never Funnel).
- **Android app**: link one or more laptops; Laptop / Network / Files tabs; background alerts; share-sheet "Send to laptop".
- **Claude Code usage** panels: optional module, shown only if `~/.claude/projects` exists on that laptop.
- No server of ours, no accounts, no telemetry. Data stays between the user's laptop and phone.

## Linking (pairing)
1. User installs the official Tailscale app on laptop + phone, same tailnet.
2. Agent installer runs `tailscale serve --bg http://127.0.0.1:<port>` (HTTPS if the tailnet has certs, else HTTP inside the tailnet).
3. Dashboard "Link a phone" shows a QR code (rendered locally, no web service) encoding
   `laptopmonitor://pair?u=<tailnet URL>&c=<one-time code>&n=<laptop name>` (code valid 10 min, single use).
   Phone camera opens the deep link → app → `POST /api/pair` → receives a per-phone **device token** (random 256-bit; agent stores only its hash).
   Fallback: tap/paste the link, or type URL + 8-char code.
4. All remote requests need `Authorization: Bearer <device token>` + the Tailscale identity headers; Funnel refused.
   Devices listed and revocable in the dashboard. Upload permission is per device (default on, toggle).
   Replaces the earlier `upload_logins` rule.

## Defaults
No personal names, emails, hostnames, tailnet names or ISP/router specifics are built in.
Android package `io.github.tushar0905.laptopmonitor`; repo https://github.com/Tushar0905/laptop-monitor.
Data cap / billing day are optional user settings (off by default).

## Platform layer (backend)
`backend/ccc/platform/{base,linux,windows,macos}.py` behind one interface: cpu, memory, disks, battery, temps,
processes, network interfaces/usage, wifi link, LAN neighbours, notifications, service install, free space.
- Linux: existing /proc, /sys, `ss`, `ip neigh`, `iw`/nmcli code moved behind the interface.
- Windows / macOS: `psutil` (+ `ipconfig`/`arp -a`/`netsh wlan` on Windows, `airport`/`wdutil`-free fallbacks and `arp -a` on macOS).
  Missing data is reported as "not available on this OS" — never faked (temps on macOS/Windows often unavailable without admin).
- Service install: systemd user unit (Linux), LaunchAgent (macOS), per-user HKCU\...\CurrentVersion\Run entry (Windows; `schtasks /SC ONLOGON` needs admin for a standard account). No admin/root.
- Desktop notifications: notify-send / osascript / PowerShell toast.
- Installers: `install.sh` (Linux/macOS), `install.ps1` (Windows): venv + prebuilt frontend + service + tailscale serve + prints the QR.

## Testing honesty
Linux: real tests on a Linux machine. Windows/macOS: unit tests with fakes; real runs via GitHub Actions
`windows-latest` / `macos-latest` runners (see `.github/workflows/ci.yml`). Not on real Windows/macOS hardware until a user tries it.

## Phases
1. Platform layer (Linux implementation, tests green), pairing and per-phone device tokens. Done.
2. Android: multi-laptop, onboarding (install Tailscale, scan QR), deep-link pairing, bearer tokens, data-cap settings. Done.
3. Windows and macOS collectors, installers, CI workflow. Done (unit-tested with fakes; CI runs the agent's tests on Windows and macOS).
4. README, privacy notes, release notes. This repository's README covers the first part.
