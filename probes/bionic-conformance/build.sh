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
BIONIC_TESTS_DIR=${BIONIC_TESTS_DIR:-}
BUILD_TMP=$(mktemp -d "$ROOT/.build.XXXXXX")
trap 'rm -rf -- "$BUILD_TMP"' EXIT

for tool in "$TOOLS/aapt" "$TOOLS/aapt2" "$TOOLS/d8" "$TOOLS/zipalign" "$TOOLS/apksigner" \
            "$ANDROID_JAR" "$CXX" "$KEYSTORE"; do
    test -f "$tool" || { echo "missing build input: $tool" >&2; exit 1; }
done

mkdir -p "$BUILD_TMP/classes" "$BUILD_TMP/dex" "$BUILD_TMP/lib/arm64-v8a" \
         "$BUILD_TMP/assets" "$BUILD_TMP/obj" "$OUT"

# Extract flattened exclusion patterns from exclusions.json into assets/
python3 - "$ROOT/exclusions.json" "$BUILD_TMP/assets/bionic_exclude_patterns.txt" <<'PY'
import json, sys
from pathlib import Path
doc = json.loads(Path(sys.argv[1]).read_text())
pats = []
for key in ("excluded_suites", "excluded_tests"):
    for entry in doc.get(key, []):
        for p in str(entry.get("pattern", "")).split(":"):
            p = p.strip()
            if p:
                pats.append(p)
Path(sys.argv[2]).write_text("\n".join(pats) + "\n")
PY

CXX_SRCS=("$ROOT/jni/bionic_conformance.cpp")
EXTRA_FLAGS=()
if [[ -n "$BIONIC_TESTS_DIR" ]]; then
    test -d "$BIONIC_TESTS_DIR" || { echo "BIONIC_TESTS_DIR not found: $BIONIC_TESTS_DIR" >&2; exit 1; }
    while IFS= read -r rel; do
        [[ -n "$rel" ]] || continue
        src="$BIONIC_TESTS_DIR/$rel"
        if [[ -f "$src" ]]; then
            CXX_SRCS+=("$src")
        else
            echo "warning: curated bionic test missing: $src" >&2
        fi
    done < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("\n".join(d.get("curated_sources",[])))' "$ROOT/exclusions.json")
    EXTRA_FLAGS+=("-Wno-unused-function" "-Wno-unused-variable" "-Wno-deprecated-declarations" "-Wno-sign-compare" "-Wno-tautological-compare")
fi

OBJ_FILES=()
for src in "${CXX_SRCS[@]}"; do
    base=$(basename "$src" .cpp)
    obj="$BUILD_TMP/obj/${base}.o"
    "$CXX" -std=c++17 -fPIC -O2 -Wall -Wno-unknown-pragmas "${EXTRA_FLAGS[@]}" \
        -I"$ROOT/jni/gtest_mini" \
        -c "$src" -o "$obj"
    OBJ_FILES+=("$obj")
done

"$CXX" -shared -fPIC -O2 -static-libstdc++ -Wl,-z,max-page-size=16384 -Wl,--no-undefined \
    -o "$BUILD_TMP/lib/arm64-v8a/libbionicconformance.so" \
    "${OBJ_FILES[@]}" -llog -lm -ldl

javac -source 8 -target 8 -Xlint:-options -cp "$ANDROID_JAR" \
    -d "$BUILD_TMP/classes" \
    "$ROOT/src/org/westlake/probe/bionic/MainActivity.java"
jar cf "$BUILD_TMP/classes.jar" -C "$BUILD_TMP/classes" .
"$TOOLS/d8" --min-api 28 --output "$BUILD_TMP/dex" "$BUILD_TMP/classes.jar"

"$TOOLS/aapt" package -f -M "$ROOT/AndroidManifest.xml" -I "$ANDROID_JAR" \
    -A "$BUILD_TMP/assets" -F "$BUILD_TMP/probe-unsigned.apk"
(
    cd "$BUILD_TMP/dex" && "$TOOLS/aapt" add "$BUILD_TMP/probe-unsigned.apk" classes.dex >/dev/null
    cd "$BUILD_TMP" && zip -q -0 "$BUILD_TMP/probe-unsigned.apk" lib/arm64-v8a/libbionicconformance.so
)
"$TOOLS/zipalign" -f -p 4 "$BUILD_TMP/probe-unsigned.apk" "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
    --key-pass pass:android --out "$BUILD_TMP/bionic-conformance-probe.apk" \
    "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" verify "$BUILD_TMP/bionic-conformance-probe.apk"
cp "$BUILD_TMP/bionic-conformance-probe.apk" "$OUT/bionic-conformance-probe.apk"
echo "built with ${#CXX_SRCS[@]} native source file(s)"
sha256sum "$OUT/bionic-conformance-probe.apk"
