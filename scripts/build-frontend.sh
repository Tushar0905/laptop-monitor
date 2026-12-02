#!/usr/bin/env bash
# Build the React frontend in a temporary directory (default under /tmp; override with CCC_BUILD_DIR) so node_modules
# stays out of the repository, then copy only the built static files into frontend/dist. Runtime needs Python only.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
BUILD="${CCC_BUILD_DIR:-${TMPDIR:-/tmp}/lmon-frontend-build-$(id -u)}"
NPM_CACHE="$BUILD/.npm-cache"
mkdir -p "$BUILD"
# sync sources (not node_modules / dist)
rsync -a --delete --exclude node_modules --exclude dist --exclude .npm-cache "$ROOT/frontend/" "$BUILD/src-root/" 2>/dev/null \
  || { rm -rf "$BUILD/src-root"; mkdir -p "$BUILD/src-root"; (cd "$ROOT/frontend" && tar --exclude=node_modules --exclude=dist -cf - .) | (cd "$BUILD/src-root" && tar -xf -); }
cd "$BUILD/src-root"
find . -type f -exec touch {} + # /tmp cleaner removes files with old mtimes
if [ ! -d "$BUILD/node_modules" ] || ! cmp -s package.json "$BUILD/package.json.installed"; then
  if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --cache "$NPM_CACHE"
  else npm install --no-audit --no-fund --cache "$NPM_CACHE"; fi
  rm -rf "$BUILD/node_modules"; mv node_modules "$BUILD/node_modules"
  cp package.json "$BUILD/package.json.installed"
  [ -f package-lock.json ] && cp package-lock.json "$ROOT/frontend/package-lock.json"
fi
ln -sfn "$BUILD/node_modules" node_modules
npx --no-install tsc -b --noEmit 2>/dev/null || npx --no-install tsc --noEmit
npx --no-install vite build --outDir "$BUILD/dist" --emptyOutDir
rm -rf "$ROOT/frontend/dist.new"; cp -r "$BUILD/dist" "$ROOT/frontend/dist.new"
rm -rf "$ROOT/frontend/dist"; mv "$ROOT/frontend/dist.new" "$ROOT/frontend/dist"
echo "built -> $ROOT/frontend/dist ($(du -sh "$ROOT/frontend/dist" | cut -f1))"
