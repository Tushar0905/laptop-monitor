# Security policy

## Reporting a vulnerability

Please report security problems **privately** by email to
**support@batinfotech.dpdns.org** with the subject line "Laptop Monitor security".
Do not open a public GitHub issue for a vulnerability.

Include what you found, the version (`ccc version`, or `android/app/version.properties` for the
phone app), your OS, and steps to reproduce. You should get an acknowledgement; this is a small
volunteer-run project, so there is no guaranteed response time.

There is **no bug bounty**.

## Scope and design notes

Laptop Monitor is a local agent plus an Android app. Things worth reviewing, and how they are meant to work
(see `docs/ARCHITECTURE.md`, `docs/FILE_SHARING.md`, `docs/PLAN.md`):

- The agent binds to `127.0.0.1` only. Remote access is only through the user's own Tailscale
  (`tailscale serve`, never Funnel), and a linked phone needs a per-phone bearer token on top of the
  Tailscale identity headers.
- Over the tailnet the only writes are the pairing exchange and file upload; there is no delete, rename
  or overwrite route, and no process-control endpoint.
- Local mutating requests require a random token and a matching `Origin`; the `Host` header is checked
  against DNS rebinding.

Reports about bypassing any of the above, path traversal in file sharing, token leakage, or the agent
becoming reachable beyond the loopback/tailnet are especially welcome.

## Supported versions

Only the latest release is supported.
