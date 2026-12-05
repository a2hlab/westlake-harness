#!/bin/bash
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SDK=${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/android-sdk}}
TOOLS="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
KEYSTORE=${WESTLAKE_DEBUG_KEYSTORE:-$HOME/.android/debug.keystore}
OUT="$ROOT/out"
BUILD_TMP=$(mktemp -d "$ROOT/.build.XXXXXX")
trap 'rm -rf -- "$BUILD_TMP"' EXIT

for tool in "$TOOLS/aapt" "$TOOLS/aapt2" "$TOOLS/d8" "$TOOLS/zipalign" "$TOOLS/apksigner" \
            "$ANDROID_JAR" "$KEYSTORE"; do
    test -f "$tool" || { echo "missing build input: $tool" >&2; exit 1; }
done

mkdir -p "$BUILD_TMP/classes" "$BUILD_TMP/dex" "$OUT"

javac -source 8 -target 8 -Xlint:-options -cp "$ANDROID_JAR" \
    -d "$BUILD_TMP/classes" \
    "$ROOT"/src/org/westlake/probe/contracts/*.java

jar cf "$BUILD_TMP/classes.jar" -C "$BUILD_TMP/classes" .
"$TOOLS/d8" --min-api 28 --output "$BUILD_TMP/dex" "$BUILD_TMP/classes.jar"
# aapt1 misclassifies <queries><provider> as an application component and
# incorrectly requires android:name. aapt2 understands the package-visibility
# grammar used by the stock X manifest.
RES_ARGS=()
if [[ -d "$ROOT/res" ]]; then
    mkdir -p "$BUILD_TMP/res_flat"
    "$TOOLS/aapt2" compile --dir "$ROOT/res" -o "$BUILD_TMP/res_flat.zip"
    RES_ARGS+=("$BUILD_TMP/res_flat.zip")
fi
# RC-65: provide AOSP 17 android:nativeService (0x010106ae) attribute definition so aapt2
# links it into AndroidManifest.xml even when compiling against android-34 SDK.
mkdir -p "$BUILD_TMP/api37/res/values"
cat > "$BUILD_TMP/api37/AndroidManifest.xml" <<'EOF'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="android"/>
EOF
cat > "$BUILD_TMP/api37/res/values/attrs.xml" <<'EOF'
<resources>
    <attr name="nativeService" format="boolean" />
    <public type="attr" name="nativeService" id="0x010106ae" />
</resources>
EOF
"$TOOLS/aapt2" compile --dir "$BUILD_TMP/api37/res" -o "$BUILD_TMP/api37.zip"
"$TOOLS/aapt2" link --allow-reserved-package-id -o "$BUILD_TMP/api37-attr.apk" \
    --manifest "$BUILD_TMP/api37/AndroidManifest.xml" "$BUILD_TMP/api37.zip"

"$TOOLS/aapt2" link -o "$BUILD_TMP/probe-unsigned.apk" -I "$ANDROID_JAR" -I "$BUILD_TMP/api37-attr.apk" \
    --manifest "$ROOT/AndroidManifest.xml" \
    --min-sdk-version 28 --target-sdk-version 34 \
    "${RES_ARGS[@]}"
(
    cd "$BUILD_TMP/dex"
    "$TOOLS/aapt" add "$BUILD_TMP/probe-unsigned.apk" classes.dex >/dev/null
)
"$TOOLS/zipalign" -f -p 4 "$BUILD_TMP/probe-unsigned.apk" "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
    --key-pass pass:android --out "$BUILD_TMP/framework-contracts-probe.apk" \
    "$BUILD_TMP/probe-aligned.apk"
"$TOOLS/apksigner" verify --verbose "$BUILD_TMP/framework-contracts-probe.apk"
cp "$BUILD_TMP/framework-contracts-probe.apk" "$OUT/framework-contracts-probe.apk"
sha256sum "$OUT/framework-contracts-probe.apk"
