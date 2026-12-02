#!/usr/bin/env bash
# Compiles the pure core (app/src/main/kotlin/**/core) with the tests and runs them on the JVM.
# Optional: set LM_LIVE_URL (e.g. http://127.0.0.1:8765) to also parse that agent's real /api/mobile and /api/network
# output. Without it those two checks are skipped; nothing is contacted by default.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOLCHAIN="${TOOLCHAIN:-$HOME/.toolchain}"
KOTLIN_HOME="${KOTLIN_HOME:-$TOOLCHAIN/kotlinc}"
OUT="$ROOT/build/test"; rm -rf "$OUT"; mkdir -p "$OUT"
if [ -n "${LM_LIVE_URL:-}" ]; then
  curl -sf --max-time 5 "$LM_LIVE_URL/api/mobile" -o "$OUT/live.json" || rm -f "$OUT/live.json"
  curl -sf --max-time 5 "$LM_LIVE_URL/api/network" -o "$OUT/net.json" || rm -f "$OUT/net.json"
fi
JAVA_OPTS="-Xmx512m" "$KOTLIN_HOME/bin/kotlinc" -no-reflect -d "$OUT/classes" \
  "$ROOT/app/src/main/kotlin/io/github/tushar0905/laptopmonitor/core" "$ROOT/app/src/test/kotlin" 2>&1 | { grep -v '^warning:' || true; }
java -Dlive.json="$OUT/live.json" -Dnet.json="$OUT/net.json" -cp "$OUT/classes:$KOTLIN_HOME/lib/kotlin-stdlib.jar" CoreTestsKt
