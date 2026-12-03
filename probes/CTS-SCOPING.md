# Layer 2.4 — Targeted AOSP CTS Scoping (`CtsContent`, `CtsWindowManager`, `CtsMedia`)

Per ADR-0010 Layer 2.4, targeted AOSP CTS modules are intentionally sequenced **after**
Khronos dEQP, AOSP `libcore`/Conscrypt, curated shared-library `bionic-unit-tests`, and the
ADR-0012 negative security suite because CTS requires an instrumentation execution plane.

## Prerequisites Before Running Upstream CTS Modules

| Requirement | Current State | Action Needed |
|---|---|---|
| `am instrument -w <pkg>/<runner>` | Not exposed on OH `aa`; Android `ActivityThread.handleBindApplication` supports `Instrumentation` | Wire `oh_android_broker` / `aa` test runner bridge OR embed an in-process `AndroidJUnitRunner` Activity wrapper |
| `android.app.UiAutomation` | OH `uitest` / `WindowManagerService` does not yet bridge Android `AccessibilityNodeInfo` child views | Expose Android decor view hierarchy through OH accessibility / authenticated test channel (also unlocks L3/L4 `uitest` visibility) |
| Test APK & target APK dual-install | Native OH BMS (`libapk_installer.so`) installs standard & split APKs cleanly | Support `android:targetPackage` shared-UID instrumentation install in `libapk_installer.so` |
| Result transport | `probes/run_suite.py` parses `[WL-CONTRACT]` & `suite.json` JSON results into `release-scorecard` | Add JUnit XML / `INSTRUMENTATION_STATUS` parser adapter emitting standard `release-scorecard` L2 entries |

## Phased CTS Bring-Up Order (Once Instrumentation Bridge Lands)

1. **`CtsContentTestCases`** — `ContentResolver`, `ContentProvider`, `PackageManager` (`<queries>` visibility), `AssetManager`, `SharedPreferences`, `Uri` permissions.
2. **`CtsWindowManagerDeviceTestCases` (curated)** — Activity lifecycle (`onResume`/`onPause`/`onStop`), dialog placement/stacking, Back/Home return, display insets / avoid-area.
3. **`CtsMediaDecoderTestCases` (software + surface subset)** — `MediaCodec` + `Surface` decode, `MediaExtractor`, `AudioTrack` / `OHAudio` stream lifecycle (excluding Widevine L1 DRM tests, which are out of scope per ADR-0010).
