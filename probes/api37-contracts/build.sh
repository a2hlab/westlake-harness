#!/bin/bash
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SDK=${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/android-sdk}}
TOOLS="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-36/android.jar"
[ -f "$ANDROID_JAR" ] || ANDROID_JAR="$SDK/platforms/android-34/android.jar"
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

mkdir -p "$BUILD_TMP/classes" "$BUILD_TMP/dex" "$BUILD_TMP/jni/lib/arm64-v8a" "$OUT"

"$CXX" -shared -fPIC -O2 -nostdlib++ -Wl,--no-undefined -Wl,-z,max-page-size=16384 \
    "$ROOT/jni/api37_probe.cpp" -ldl \
    -o "$BUILD_TMP/jni/lib/arm64-v8a/libapi37_probe.so"

"$CXX" -shared -fPIC -O2 -nostdlib++ -Wl,--no-undefined -Wl,-z,max-page-size=16384 \
    "$ROOT/jni/dcl_helper.cpp" \
    -o "$BUILD_TMP/jni/lib/arm64-v8a/libdcl_helper.so"

javac -source 8 -target 8 -Xlint:-options -cp "$ANDROID_JAR" \
    -d "$BUILD_TMP/classes" \
    "$ROOT/src/org/westlake/probe/api37/MainActivity.java"
jar cf "$BUILD_TMP/classes.jar" -C "$BUILD_TMP/classes" .
"$TOOLS/d8" --min-api 28 --output "$BUILD_TMP/dex" "$BUILD_TMP/classes.jar"

"$TOOLS/aapt2" link -o "$BUILD_TMP/probe-unsigned.apk" -I "$ANDROID_JAR" \
    --manifest "$ROOT/AndroidManifest.xml" \
    --min-sdk-version 28 --target-sdk-version 37

(
    cd "$BUILD_TMP/dex"
    "$TOOLS/aapt" add "$BUILD_TMP/probe-unsigned.apk" classes.dex >/dev/null
)
(
    cd "$BUILD_TMP/jni"
    "$TOOLS/aapt" add "$BUILD_TMP/probe-unsigned.apk" \
        lib/arm64-v8a/libapi37_probe.so \
        lib/arm64-v8a/libdcl_helper.so >/dev/null
)

"$TOOLS/zipalign" -f -p 4 "$BUILD_TMP/probe-unsigned.apk" "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
    --key-pass pass:android --out "$BUILD_TMP/api37-contracts-probe.apk" \
    "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" verify "$BUILD_TMP/api37-contracts-probe.apk"
cp "$BUILD_TMP/api37-contracts-probe.apk" "$OUT/api37-contracts-probe.apk"
sha256sum "$OUT/api37-contracts-probe.apk"
