#!/usr/bin/env bash
# Creates the release signing key (keystore/release.jks + keystore/release.properties, both git-ignored).
# BACK THESE UP: whoever holds this key is the only one who can publish updates that install over existing installs.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KS="$ROOT/keystore"
[ -e "$KS/release.jks" ] && { echo "keystore/release.jks already exists; not overwriting." >&2; exit 1; }
mkdir -p "$KS"; chmod 700 "$KS"
PW="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)"
keytool -genkeypair -keystore "$KS/release.jks" -storetype PKCS12 -storepass "$PW" -keypass "$PW" \
    -alias laptopmonitor -keyalg RSA -keysize 4096 -validity 10950 \
    -dname "CN=Laptop Monitor,O=Laptop Monitor open-source project" >/dev/null
umask 077
printf 'STORE_FILE=release.jks\nSTORE_PASSWORD=%s\nKEY_ALIAS=laptopmonitor\nKEY_PASSWORD=%s\n' "$PW" "$PW" > "$KS/release.properties"
chmod 600 "$KS/release.jks" "$KS/release.properties"
echo "Created $KS/release.jks and release.properties. Back both up somewhere safe; never commit them."
