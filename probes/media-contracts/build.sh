#!/bin/bash
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SDK=${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/android-sdk}}
TOOLS="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
NDK=${ANDROID_NDK:-$SDK/ndk/25.2.9519653}
CXX="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android30-clang++"
KEYSTORE=${WESTLAKE_DEBUG_KEYSTORE:-$HOME/.android/debug.keystore}
OUT="$ROOT/out"
BUILD_TMP=$(mktemp -d "$ROOT/.build.XXXXXX")
trap 'rm -rf -- "$BUILD_TMP"' EXIT

for tool in "$TOOLS/aapt" "$TOOLS/aapt2" "$TOOLS/d8" "$TOOLS/zipalign" "$TOOLS/apksigner" \
            "$ANDROID_JAR" "$CXX" "$KEYSTORE"; do
    test -f "$tool" || { echo "missing build input: $tool" >&2; exit 1; }
done

mkdir -p "$BUILD_TMP/classes" "$BUILD_TMP/dex" "$BUILD_TMP/lib/arm64-v8a" "$OUT"

"$CXX" -std=c++17 -shared -fPIC -O2 -Wall -nostdlib++ -Wl,-z,max-page-size=16384 -Wl,--no-undefined \
    -o "$BUILD_TMP/lib/arm64-v8a/librc58_surface_helper.so" \
    "$ROOT/jni/rc58_surface_helper.cpp" -laaudio -landroid -lmediandk -llog -lm

javac -source 8 -target 8 -Xlint:-options -cp "$ANDROID_JAR" \
    -d "$BUILD_TMP/classes" \
    "$ROOT/src/org/westlake/probe/media/MainActivity.java"

jar cf "$BUILD_TMP/classes.jar" -C "$BUILD_TMP/classes" .
"$TOOLS/d8" --min-api 28 --output "$BUILD_TMP/dex" "$BUILD_TMP/classes.jar"
# aapt1 misclassifies <queries><provider> as an application component and
# incorrectly requires android:name. aapt2 understands the package-visibility
# grammar used by the stock X manifest.
"$TOOLS/aapt2" link -o "$BUILD_TMP/probe-unsigned.apk" -I "$ANDROID_JAR" \
    --manifest "$ROOT/AndroidManifest.xml" -A "$ROOT/assets" \
    --min-sdk-version 28 --target-sdk-version 34
(
    cd "$BUILD_TMP/dex"
    "$TOOLS/aapt" add "$BUILD_TMP/probe-unsigned.apk" classes.dex >/dev/null
    cd "$BUILD_TMP"
    zip -q -0 "$BUILD_TMP/probe-unsigned.apk" lib/arm64-v8a/librc58_surface_helper.so
)
"$TOOLS/zipalign" -f -p 4 "$BUILD_TMP/probe-unsigned.apk" "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
    --key-pass pass:android --out "$BUILD_TMP/media-contracts-probe.apk" \
    "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" verify --verbose "$BUILD_TMP/media-contracts-probe.apk"
cp "$BUILD_TMP/media-contracts-probe.apk" "$OUT/media-contracts-probe.apk"
sha256sum "$OUT/media-contracts-probe.apk"
