#!/usr/bin/env bash
#
# Laptop Monitor (public app) build script (no Gradle). Toolchain: TOOLCHAIN dir (default ~/.toolchain) holding kotlinc/ and r8-*.jar.
#
#   ./build.sh            build the debug APK
#   ./build.sh release    build the signed release APK (same code as debug, release-signed)
#   SHRINK=1 ./build.sh release   …additionally shrunk with R8 (smaller, see make_dex)
#   ./build.sh all        both
#   ./build.sh bundle     signed Android App Bundle (.aab) for Google Play, same code as `release`
#   ./build.sh compile    compile only, no APK (used by tools/run-tests.sh)
#   ./build.sh clean      remove build outputs (never touches deliverables/)
#
# Pipeline: aapt2 (resources) -> kotlinc (code) -> D8/R8 (dex) -> zipalign -> apksigner
#
# Environment overrides:
#   ANDROID_HOME   Android SDK location            (default /opt/android-sdk)
#   BUILD_DIR      where intermediates go          (default ./build)
#   JAVA           java binary                     (default: java on PATH)
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

SDK="${ANDROID_HOME:-/opt/android-sdk}"
BUILD_TOOLS_VERSION="34.0.0"
COMPILE_SDK="34"
MIN_SDK="31"
TARGET_SDK="34"

BT="$SDK/build-tools/$BUILD_TOOLS_VERSION"
ANDROID_JAR="$SDK/platforms/android-$COMPILE_SDK/android.jar"
TOOLCHAIN="${TOOLCHAIN:-$HOME/.toolchain}"
KOTLIN_HOME="${KOTLIN_HOME:-$TOOLCHAIN/kotlinc}"
R8_JAR="$(ls "$TOOLCHAIN"/r8-*.jar 2>/dev/null | sort | tail -1 || true)"
JAVA="${JAVA:-java}"
BUILD_DIR="${BUILD_DIR:-$ROOT/build}"
OUT_DIR="$ROOT/deliverables"
# bundletool (only for `bundle`).
BUNDLETOOL="${BUNDLETOOL:-$TOOLCHAIN/bundletool/bundletool.jar}"

APP_DIR="$ROOT/app"
MAIN="$APP_DIR/src/main"

# Conservative memory limits (override with KOTLIN_XMX / DEX_XMX).
KOTLIN_XMX="${KOTLIN_XMX:-768m}"
DEX_XMX="${DEX_XMX:-768m}"

# shellcheck disable=SC1091
source "$APP_DIR/version.properties"   # VERSION_NAME, VERSION_CODE, APPLICATION_ID, NAMESPACE

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

free_mb() { df -Pm "$1" 2>/dev/null | awk 'NR==2 {print $4}'; }

check_space() {
    # Refuse to start rather than half-write files on a full disk.
    local dir="$1" need="$2" have
    mkdir -p "$dir" 2>/dev/null || die "cannot create $dir (disk full or no permission?)"
    have="$(free_mb "$dir")"
    if [ "${have:-0}" -lt "$need" ]; then
        die "only ${have:-0} MB free at $dir (need at least $need MB). Free some space and re-run."
    fi
}

check_tools() {
    [ -x "$BT/aapt2" ]        || die "aapt2 not found at $BT (set ANDROID_HOME)"
    [ -f "$ANDROID_JAR" ]     || die "android.jar not found at $ANDROID_JAR"
    [ -x "$KOTLIN_HOME/bin/kotlinc" ] || die "Kotlin compiler missing. Set KOTLIN_HOME / TOOLCHAIN to a kotlinc + r8 toolchain"
    [ -n "$R8_JAR" ] && [ -f "$R8_JAR" ] || die "R8 jar missing. Set KOTLIN_HOME / TOOLCHAIN to a kotlinc + r8 toolchain"
    command -v "$JAVA" >/dev/null || die "java not found"
    command -v zip >/dev/null     || die "zip not found"
}

ensure_debug_keystore() {
    local ks="$ROOT/keystore/debug.keystore"
    if [ ! -f "$ks" ]; then
        say "Creating debug keystore (keystore/debug.keystore)"
        mkdir -p "$ROOT/keystore"
        keytool -genkeypair -keystore "$ks" -storepass android -keypass android \
            -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
            -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
    fi
}

compile_resources() {
    local variant="$1"
    local work="$BUILD_DIR/$variant"
    say "[$variant] Compiling resources (aapt2)"
    rm -rf "$work/res.zip" "$work/gen" "$work/res.apk"
    mkdir -p "$work/gen"
    "$BT/aapt2" compile --dir "$MAIN/res" -o "$work/res.zip"
    local link_args=(
        link -o "$work/res.apk"
        -I "$ANDROID_JAR"
        --manifest "$MAIN/AndroidManifest.xml"
        --java "$work/gen"
        --proguard "$work/aapt-rules.pro"
        --min-sdk-version "$MIN_SDK"
        --target-sdk-version "$TARGET_SDK"
        --version-code "$VERSION_CODE"
        --version-name "$VERSION_NAME"
        --rename-manifest-package "$APPLICATION_ID"
        -A "$MAIN/assets"
        --no-version-vectors
    )
    [ "$variant" = "debug" ] && link_args+=(--debug-mode)
    "$BT/aapt2" "${link_args[@]}" "$work/res.zip"
    if [ "${WANT_BUNDLE:-0}" = "1" ]; then
        # Same resources in protobuf format: the input of an app bundle.
        local proto_args=("${link_args[@]}"); proto_args[2]="$work/res-proto.apk"
        "$BT/aapt2" "${proto_args[@]}" --proto-format "$work/res.zip"
    fi
}

# Android App Bundle: base module (protobuf resources + dex) -> bundletool -> JAR signature with the release key.
make_bundle() {
    local work="$BUILD_DIR/release" props="$ROOT/keystore/release.properties"
    local base="$work/aab-base" aab="$OUT_DIR/LaptopMonitor-$VERSION_NAME-release.aab"
    [ -f "$BUNDLETOOL" ] || die "bundletool not found: $BUNDLETOOL"
    [ -f "$props" ] || die "no release keystore. Run: tools/make-release-keystore.sh"
    say "[release] Building AAB"
    rm -rf "$base" "$work/base.zip"; mkdir -p "$base/manifest" "$base/dex"
    (cd "$base" && unzip -q "$work/res-proto.apk" && mv AndroidManifest.xml manifest/AndroidManifest.xml)
    cp "$work"/dex/classes*.dex "$base/dex/"
    (cd "$base" && zip -q -r -X "$work/base.zip" .)
    rm -f "$aab"
    "$JAVA" -jar "$BUNDLETOOL" build-bundle --modules="$work/base.zip" --output="$aab" || die "bundletool failed"
    # shellcheck disable=SC1090
    source "$props"
    BB_KS="$STORE_PASSWORD" BB_KEY="$KEY_PASSWORD" "$JAVA" --add-modules jdk.jartool -m jdk.jartool/sun.security.tools.jarsigner.Main \
        -keystore "$ROOT/keystore/$STORE_FILE" -storepass:env BB_KS -keypass:env BB_KEY \
        -sigalg SHA256withRSA -digestalg SHA-256 "$aab" "$KEY_ALIAS" >/dev/null || die "AAB signing failed"
    say "[release] OK: $aab ($(du -h "$aab" | cut -f1))"
}

compile_kotlin() {
    local variant="$1"
    local work="$BUILD_DIR/$variant"
    say "[$variant] Compiling Kotlin"
    rm -rf "$work/classes"
    mkdir -p "$work/classes"
    # R.java is passed as *source* only: its constants are inlined by kotlinc, so no
    # Java compiler (JDK) is needed. verify_no_r_refs() below checks that assumption.
    JAVA_OPTS="-Xmx$KOTLIN_XMX" "$KOTLIN_HOME/bin/kotlinc" \
        -no-jdk -no-reflect -jvm-target 1.8 \
        -cp "$ANDROID_JAR" \
        -d "$work/classes" \
        "$MAIN/kotlin" "$work/gen" 2>&1 | { grep -v '^warning: .*experimental' || true; }
    [ -n "$(find "$work/classes" -name '*.class' -print -quit)" ] || die "Kotlin compilation produced no classes"
}

verify_no_r_refs() {
    local variant="$1"
    local work="$BUILD_DIR/$variant" pkg_path
    pkg_path="$(echo "$NAMESPACE" | tr . /)/R"
    if grep -rlq -- "$pkg_path\\\$" "$work/classes" 2>/dev/null; then
        die "compiled code references the R class at runtime (non-constant R field, e.g. R.styleable). R.java is not compiled in this build — avoid those references."
    fi
}

make_dex() {
    local variant="$1"
    local work="$BUILD_DIR/$variant"
    rm -rf "$work/dex"; mkdir -p "$work/dex"
    local classes
    mapfile -t classes < <(find "$work/classes" -name '*.class')
    if [ "$variant" = "release" ] && [ "${SHRINK:-0}" = "1" ]; then
        # Optional: R8 removes unused code (APK ~180 KB instead of ~950 KB). The shrunk
        # code is different bytecode from what the automated tests run, so it is opt-in
        # until it has been tried on a real phone.
        say "[$variant] Shrinking + dexing (R8)"
        "$JAVA" "-Xmx$DEX_XMX" -cp "$R8_JAR" com.android.tools.r8.R8 --release \
            --lib "$ANDROID_JAR" --min-api "$MIN_SDK" \
            --pg-conf "$APP_DIR/proguard-rules.pro" --pg-conf "$work/aapt-rules.pro" \
            --pg-map-output "$work/mapping.txt" \
            --output "$work/dex" \
            "${classes[@]}" "$KOTLIN_HOME/lib/kotlin-stdlib.jar"
    else
        local mode="--debug"
        [ "$variant" = "release" ] && mode="--release"
        say "[$variant] Dexing (D8)"
        "$JAVA" "-Xmx$DEX_XMX" -cp "$R8_JAR" com.android.tools.r8.D8 "$mode" \
            --lib "$ANDROID_JAR" --min-api "$MIN_SDK" \
            --output "$work/dex" \
            "${classes[@]}" "$KOTLIN_HOME/lib/kotlin-stdlib.jar"
    fi
    [ -f "$work/dex/classes.dex" ] || die "dexing produced no classes.dex"
}

package_and_sign() {
    local variant="$1"
    local work="$BUILD_DIR/$variant"
    local unsigned="$work/unsigned.apk" aligned="$work/aligned.apk"
    local suffix="$variant"
    [ "$variant" = "release" ] && [ "${SHRINK:-0}" = "1" ] && suffix="release-shrunk"
    local final="$OUT_DIR/LaptopMonitor-$VERSION_NAME-$suffix.apk"
    say "[$variant] Packaging"
    cp "$work/res.apk" "$unsigned"
    (cd "$work/dex" && zip -q -j "$unsigned" classes*.dex)
    "$BT/zipalign" -f -p 4 "$unsigned" "$aligned"

    local sign_args=(--v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true)
    if [ "$variant" = "release" ]; then
        local props="$ROOT/keystore/release.properties"
        [ -f "$props" ] || die "no release keystore. Run: tools/make-release-keystore.sh"
        # shellcheck disable=SC1090
        source "$props"   # STORE_FILE, STORE_PASSWORD, KEY_ALIAS, KEY_PASSWORD
        # Passwords go through the environment so they never show up in the process list.
        export LM_STORE_PASSWORD="$STORE_PASSWORD" LM_KEY_PASSWORD="$KEY_PASSWORD"
        sign_args+=(--ks "$ROOT/keystore/$STORE_FILE" --ks-pass env:LM_STORE_PASSWORD
                    --ks-key-alias "$KEY_ALIAS" --key-pass env:LM_KEY_PASSWORD)
    else
        ensure_debug_keystore
        sign_args+=(--ks "$ROOT/keystore/debug.keystore" --ks-pass pass:android
                    --ks-key-alias androiddebugkey --key-pass pass:android)
    fi
    say "[$variant] Signing"
    mkdir -p "$OUT_DIR"
    "$BT/apksigner" -J-enable-native-access=ALL-UNNAMED sign "${sign_args[@]}" --out "$final" "$aligned"
    rm -f "$final.idsig"
    "$BT/apksigner" -J-enable-native-access=ALL-UNNAMED verify --min-sdk-version "$MIN_SDK" "$final" \
        || die "signature verification failed for $final"
    if [ -f "$work/mapping.txt" ] && [ "$suffix" = "release-shrunk" ]; then
        cp "$work/mapping.txt" "$OUT_DIR/LaptopMonitor-$VERSION_NAME-release-shrunk-mapping.txt"
    fi
    say "[$variant] OK: $final ($(du -h "$final" | cut -f1))"
}

build_variant() {
    local variant="$1"
    check_space "$BUILD_DIR" 60
    check_space "$OUT_DIR" 20
    compile_resources "$variant"
    compile_kotlin "$variant"
    verify_no_r_refs "$variant"
    make_dex "$variant"
    package_and_sign "$variant"
}

case "${1:-debug}" in
    debug|release)
        check_tools; build_variant "${1:-debug}" ;;
    all)
        check_tools; build_variant debug; build_variant release ;;
    bundle)
        check_tools; WANT_BUNDLE=1 build_variant release; make_bundle ;;
    compile)
        # Resources + Kotlin only (what the tests need); leaves deliverables/ untouched.
        check_tools
        check_space "$BUILD_DIR" 60
        compile_resources debug
        compile_kotlin debug
        verify_no_r_refs debug ;;
    clean)
        # Only ever removes this project's own build directory.
        case "$BUILD_DIR" in
            "$ROOT/build"|/tmp/*) rm -rf -- "$BUILD_DIR"; say "Removed $BUILD_DIR" ;;
            *) die "refusing to clean unexpected BUILD_DIR: $BUILD_DIR" ;;
        esac ;;
    *)
        die "usage: $0 [debug|release|all|bundle|compile|clean]" ;;
esac
