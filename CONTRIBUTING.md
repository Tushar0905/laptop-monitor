# Contributing to Laptop Monitor

Thanks for helping. Please read `docs/ARCHITECTURE.md` and `docs/PLAN.md` first.

## Layout

- `backend/ccc/` Python agent (FastAPI + uvicorn, SQLite); per-OS code in `backend/ccc/platform/`
- `backend/tests/` pytest suite (fixtures labelled `SYNTHETIC_`)
- `frontend/` React + TypeScript + Vite + Tailwind dashboard
- `android/` Android app (Kotlin, framework only, built without Gradle)
- `install/` installers: `install.sh` (Linux/macOS), `install.ps1` (Windows)

## Backend: set up and test

Python 3.11 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest     # Windows: .venv\Scripts\pip ...
.venv/bin/python -m pytest -q                         # from the repository root
```

This is exactly what CI runs on Linux, Windows and macOS (`.github/workflows/ci.yml`). Some tests are skipped
when a tool is missing (`shellcheck`, `pwsh`) or on another OS.

Run the agent from a checkout without installing: `PYTHONPATH=backend .venv/bin/python -m ccc.cli serve`
(listens on 127.0.0.1:8765). Use throw-away `CCC_DATA_DIR` / `CCC_CONFIG_DIR` while developing so your real data is untouched.

## Frontend

Node.js 20.

```bash
cd frontend
npm ci
npm run build      # type-check + production build into frontend/dist
npm test           # vitest
npm run dev        # dev server, proxies /api to 127.0.0.1:8765
```

`frontend/dist` is git-ignored; the installers copy it, so build it before running an installer from a checkout
(`scripts/build-frontend.sh` does the same on Linux/macOS).

## Android app

Needs a Java runtime, an Android SDK (build-tools 34.0.0, platforms/android-34; set `ANDROID_HOME`) and a
`TOOLCHAIN` directory (default `~/.toolchain`) containing `kotlinc/` (Kotlin command-line compiler) and an `r8-*.jar`.

```bash
cd android
tools/run-tests.sh          # pure-Kotlin core tests on the JVM (no phone, no emulator)
./build.sh                  # debug APK -> android/deliverables/
```

Debug builds are signed with an auto-generated, git-ignored `keystore/debug.keystore`. Release signing is
optional: `tools/make-release-keystore.sh` creates your own `keystore/release.jks` and `release.properties`
(both git-ignored; never commit them). The Android tests are not part of CI because the toolchain is not a
standard GitHub runner image.

## Code style

- Python: match the existing style (type hints, small pure functions, no new dependencies without discussion).
  Collectors must report "not available" rather than invent data.
- Never log or store message content, credentials or full home paths. Command lines pass through the
  existing redaction in `sysmon.py`.
- Android: framework APIs only (no AndroidX); pure logic in `core/` with a JVM test.
- Keep Windows, macOS and Linux behaviour in `backend/ccc/platform/`, behind the shared interface.
- Test fixtures must be synthetic: no real hostnames, emails, tailnet names or paths.

## Pull requests

- Say what changed and why, and how you tested it. State which OS you ran it on; Windows and macOS are only
  unit-tested with fakes unless you tried them for real.
- Add or update tests and run the full backend suite (and `npm test` for frontend changes).
- Never commit keystores, passwords, APKs, databases or `token` files.
- By contributing you agree your work is released under the MIT license.
