#!/usr/bin/env bash
# Laptop Monitor installer for Linux and macOS. No sudo/root: everything goes under your home directory.
#
#   ./install/install.sh                 install, or upgrade when already installed (safe to re-run)
#   ./install/install.sh --uninstall     stop and remove the service, launcher, venv and app (keeps your data)
#   ./install/install.sh --uninstall --purge   ... and also delete settings, database and pairing tokens
# Options: --source DIR (tree to install from; default: the folder this script lives in), --no-service, --no-remote
#
# Run it from an unpacked release (laptop-monitor-<version>.tar.gz, which already contains the built frontend) or from a
# checkout (then build the frontend first: scripts/build-frontend.sh).
set -euo pipefail

MIN_PY_MAJOR=3
MIN_PY_MINOR=11
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$here")"
DO_UNINSTALL=0; PURGE=0; WITH_SERVICE=1; WITH_REMOTE=1

while [ $# -gt 0 ]; do
  case "$1" in
    --uninstall) DO_UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --no-service) WITH_SERVICE=0 ;;
    --no-remote) WITH_REMOTE=0 ;;
    --source) shift; SRC="${1:?--source needs a directory}" ;;
    -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# ---- where things live (same locations the app itself uses; CCC_DATA_DIR / CCC_CONFIG_DIR override them)
case "$(uname -s)" in
  Linux)  OS=linux;  DEFAULT_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/laptop-monitor" ;;
  Darwin) OS=macos;  DEFAULT_DATA="$HOME/Library/Application Support/Laptop Monitor" ;;
  *) die "unsupported OS $(uname -s): use install.ps1 on Windows" ;;
esac
DATA="${CCC_DATA_DIR:-$DEFAULT_DATA}"
APP="$DATA/app"
VENV="$DATA/venv"
BIN="$HOME/.local/bin"
LAUNCHER="$BIN/ccc"
VPY="$VENV/bin/python"

ccc() { "$VPY" -m ccc.cli "$@"; }

# true when $LAUNCHER is missing or is the shim this installer writes (never clobber/delete someone else's `ccc`)
our_launcher() { [ ! -e "$LAUNCHER" ] || grep -q 'ccc\.cli' "$LAUNCHER" 2>/dev/null; }

# --purge: delete the whole data folder only when it is the default one; a CCC_DATA_DIR pointing at a shared folder
# ($HOME, /, Documents ...) only loses the files Laptop Monitor itself creates.
purge_data() {
  local d="$1" real home_real n
  [ -n "$d" ] && [ -d "$d" ] || return 0
  real="$(cd "$d" && pwd -P)"; home_real="$(cd "$HOME" && pwd -P)"
  case "$real" in
    /|"$home_real"|"$home_real/.local"|"$home_real/.local/share"|"$home_real/.config"|"$home_real/Library"|"$home_real/Library/Application Support")
      say "Not deleting $real (not a Laptop Monitor folder)."; return 0 ;;
  esac
  case "$home_real/" in "$real"/*) say "Not deleting $real (it contains your home folder)."; return 0 ;; esac
  if [ "$real" = "$(cd "$DEFAULT_DATA" 2>/dev/null && pwd -P)" ]; then rm -rf "${real:?}"; return 0; fi
  for n in ccc.sqlite3 ccc.sqlite3-wal ccc.sqlite3-shm ccc.sqlite3-journal token statusline logs backups settings.json ccc.pid; do
    rm -rf "${real:?}/$n"
  done
  rm -f "${real:?}"/export-*
  rmdir "$real" 2>/dev/null || say "Kept $real: it also contains files that are not Laptop Monitor's."
}

find_tailscale() {
  if command -v tailscale >/dev/null 2>&1; then command -v tailscale; return 0; fi
  local p
  for p in /Applications/Tailscale.app/Contents/MacOS/Tailscale /usr/local/bin/tailscale /opt/homebrew/bin/tailscale; do
    if [ -x "$p" ]; then printf '%s\n' "$p"; return 0; fi
  done
  return 1
}

# ------------------------------------------------------------------------------------------------ uninstall
if [ "$DO_UNINSTALL" = 1 ]; then
  if [ -x "$VPY" ]; then
    find_tailscale >/dev/null 2>&1 && ccc remote off >/dev/null 2>&1 || true
    ccc stop >/dev/null 2>&1 || true
    ccc uninstall-service || true
  fi
  if our_launcher; then rm -f "$LAUNCHER"; else say "Leaving $LAUNCHER alone: it is not Laptop Monitor's."; fi
  # only folders this installer made (a CCC_DATA_DIR such as $HOME may hold a `venv`/`app` of the user's own)
  [ -f "$VENV/pyvenv.cfg" ] && rm -rf "${VENV:?}"
  for d in "$APP" "$APP.new" "$APP.old"; do [ -f "$d/backend/ccc/cli.py" ] && rm -rf "${d:?}"; done
  if [ "$PURGE" = 1 ]; then
    purge_data "$DATA"
    [ -n "${CCC_CONFIG_DIR:-}" ] || rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/laptop-monitor" "$HOME/Library/Application Support/Laptop Monitor"
    say "Laptop Monitor removed, including its settings and data."
  else
    say "Laptop Monitor removed. Your data is kept in: $DATA  (add --purge to delete it too)"
  fi
  exit 0
fi

# ------------------------------------------------------------------------------------------------ install / upgrade
find_python() {
  local c
  for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3 python; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c "import sys; sys.exit(0 if sys.version_info >= ($MIN_PY_MAJOR, $MIN_PY_MINOR) else 1)" 2>/dev/null; then
      command -v "$c"; return 0
    fi
  done
  return 1
}

PY="$(find_python)" || die "Python $MIN_PY_MAJOR.$MIN_PY_MINOR or newer is required but was not found (try: set PYTHON=/path/to/python3)."
[ -f "$SRC/backend/ccc/cli.py" ] || die "$SRC does not look like a Laptop Monitor tree (backend/ccc/cli.py missing). Use --source DIR."
[ -f "$SRC/requirements.txt" ] || die "requirements.txt missing in $SRC"

case "$VPY" in *[\"\$\`\\]*) die "the install path $VPY contains a quote, \$, \` or backslash; set CCC_DATA_DIR to a simpler path" ;; esac
say "Installing Laptop Monitor ($OS) into: $DATA"
mkdir -p "$DATA"

# 1. the app files (skipped when re-running from the installed copy itself)
if [ "$(cd "$SRC" && pwd -P)" != "$(mkdir -p "$APP" && cd "$APP" && pwd -P)" ]; then
  rm -rf "$APP.new"; mkdir -p "$APP.new"
  for item in backend scripts requirements.txt ccc LICENSE pyproject.toml install frontend/dist docs; do
    [ -e "$SRC/$item" ] || continue
    mkdir -p "$APP.new/$(dirname "$item")"
    cp -R "$SRC/$item" "$APP.new/$item"
  done
  find "$APP.new" -name __pycache__ -type d -prune -exec rm -rf {} +
  rm -rf "$APP.old"
  [ ! -d "$APP" ] || mv "$APP" "$APP.old"
  mv "$APP.new" "$APP"
  rm -rf "$APP.old"
fi
[ -f "$APP/frontend/dist/index.html" ] ||
  say "warning: no built frontend (frontend/dist) in the source: the API works but the dashboard page will be empty. Use a release archive or run scripts/build-frontend.sh, then re-run this installer."

# 2. virtualenv + dependencies (needs network for pip on first run / upgrades)
if [ -x "$VPY" ] && ! "$VPY" -c "import sys; sys.exit(0 if sys.version_info >= ($MIN_PY_MAJOR, $MIN_PY_MINOR) else 1)" 2>/dev/null; then
  rm -rf "$VENV"
fi
[ -x "$VPY" ] || "$PY" -m venv "$VENV" || die "could not create a virtualenv (on Debian/Ubuntu: apt install python3-venv)"
"$VPY" -m pip install --quiet --disable-pip-version-check -r "$APP/requirements.txt" || die "pip install failed (no network?)"
site="$("$VPY" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
printf '%s\n' "$APP/backend" > "$site/laptop-monitor.pth"

# 3. the `ccc` command
mkdir -p "$BIN"
our_launcher || die "$LAUNCHER already exists and is not Laptop Monitor's; move it away and re-run"
printf '#!/bin/sh\nexec "%s" -m ccc.cli "$@"\n' "$VPY" > "$LAUNCHER"
chmod 0755 "$LAUNCHER"
"$VPY" -m ccc.cli version >/dev/null || die "installed files do not start; see the message above"

# 4. background service (starts at login) + start now
if [ "$WITH_SERVICE" = 1 ]; then
  if ccc install-service; then
    ccc start || say "The service is installed but did not answer yet; check: $LAUNCHER logs"
  else
    say "Could not install an autostart service here; starting in the background instead (it will not restart at login)."
    ccc start || say "Start failed; run it in a terminal with: $LAUNCHER serve"
  fi
fi

# 5. phone access over Tailscale (optional)
REMOTE_MSG=""
if [ "$WITH_REMOTE" = 1 ] && [ "$WITH_SERVICE" = 1 ]; then
  if find_tailscale >/dev/null; then
    if ! ccc remote on; then
      REMOTE_MSG="Tailscale is installed but not signed in. Sign in to it, then run: $LAUNCHER remote on"
    fi
  else
    REMOTE_MSG="For phone access: install Tailscale (https://tailscale.com/download) on this laptop and your phone, sign in to the same account, then run: $LAUNCHER remote on"
  fi
fi

# 6. what next
say ""
say "Laptop Monitor is installed."
say "  Dashboard : $(ccc url)"
say "  Command   : $LAUNCHER  (start|stop|status|logs|pair|remote ...)"
case ":$PATH:" in *":$BIN:"*) ;; *) say "  Note      : add $BIN to your PATH to type just 'ccc'." ;; esac
[ -z "$REMOTE_MSG" ] || say "  Phone     : $REMOTE_MSG"
say "  Link a phone: install the Laptop Monitor Android app, then open the dashboard > Phones > Link a phone"
say "                (or run '$LAUNCHER pair' to print a code and QR) and scan it with the app."
say "  Upgrade   : unpack the new release and run this installer again."
