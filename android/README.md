# Laptop Monitor (Android app)

Native app (Kotlin, framework only, no AndroidX/Gradle) for the Laptop Monitor agent. Link one or more of your own
laptops through Tailscale, then see their status (Laptop / Network / Files tabs), get background alerts and send files
from the share sheet ("Send to laptop"). No account, no server of ours, no telemetry.

- **Linking**: install Tailscale on phone and laptop (same account), open the agent's dashboard, Phones, Link a phone, scan the QR code
  with the phone camera (it opens `laptopmonitor://pair?u=<url>&c=<code>&n=<name>`), confirm. Fallback: paste the link, or type address + code.
  The app trades the one-time code for a per-phone device token (`POST /api/pair`) and sends it as `Authorization: Bearer` on every request.
- **Tokens** are stored only in app-private storage, encrypted with an Android Keystore AES-GCM key.
- **Unlink** forgets a laptop on the phone. Also remove the phone on the laptop (Phones page) to cut its access for good.
  If the laptop removes the phone, the app shows "unlinked on the laptop" and asks to link again (one notification, no spam).
- Only `*.ts.net` addresses are accepted; cleartext HTTP is allowed only for `ts.net` (see `res/xml/network_security_config.xml`),
  and a token goes over plain HTTP only if the name resolves to a Tailscale address (100.64.0.0/10, fd7a:115c:a1e0::/48).
  Requests never follow redirects and never use a proxy. No backup or device-to-device transfer of app data.
- **Share sheet**: "Send to laptop" always asks before sending (names the files and the laptop), so another app can't push files silently.
- Data cap / billing day are optional laptop settings (off by default): the app shows the cap card and alerts only if the laptop reports a cap.
  The Claude usage card shows only if the laptop reports it.

## Build

- `./build.sh debug|release|all` -> `deliverables/LaptopMonitor-<version>-<variant>.apk`. Needs a toolchain directory
  (`TOOLCHAIN`, default `~/.toolchain`) with `kotlinc/` and `r8-*.jar`, plus the Android SDK (`ANDROID_HOME`, build-tools 34, android-34).
- Package id and version: `app/version.properties` (`APPLICATION_ID` is a placeholder; change it there only).
- Tests: `tools/run-tests.sh` (pure core on the JVM). Set `LM_LIVE_URL=http://127.0.0.1:<port>` to also parse a running agent's payloads.
- Signing key: `tools/make-release-keystore.sh` creates `keystore/release.jks` + `release.properties` (git-ignored).
  **Back them up.** Losing the key means users must uninstall to update.

## Alerts (once each, with hysteresis, per laptop, prefixed with the laptop's name)

Offline >= 3 min / back online, CPU >= 92 C, memory >= 92 %, non-removable disk < 2 GB free, battery <= 20 % unplugged,
Claude 5-hour limit >= 90 % (if the laptop has the Claude module), metrics stale, new warning/critical agent alerts,
home internet down, new device on the Wi-Fi, data cap (if set on the laptop).
While the phone sleeps Android limits checks to roughly every 10-15 minutes; allow unrestricted battery use for best results.
