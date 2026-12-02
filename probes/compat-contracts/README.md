# Compat Contracts Probe

Deterministic white-box regression probe (`probes/compat-contracts`) locking in six concrete
runtime compatibility bug classes identified during Westlake & nanhaiplus live fleet bring-up
(ADR-0010 Step 8 Bug-to-Contract Ratchet):

1. `pm:cross-pkg-locate-apk` — Cross-package `PackageManager.getApplicationInfo` / `getPackageInfo`
   must return a non-null, readable `sourceDir` for installed sibling packages (e.g., GMS/Play
   Store) without failing with cross-package BMS denial (`SERVICE_INVALID`).
2. `am:foreign-process-provider-dex-absent` — Declares both `.LocalProbeProvider` (in-DEX, main
   process) and `.MissingForeignProvider` (`android:process=":notification"`, intentionally absent
   from APK DEXes). Main process `bindApplication` must install `.LocalProbeProvider` and skip the
   DEX-absent foreign-process provider cleanly (Meta `:notification` bind crash class).
3. `pm:gles-feature-info-ordering` — `PackageManager.getSystemAvailableFeatures()` must expose a
   valid GLES >= 3.0 `FeatureInfo` (`name == null`, `reqGlEsVersion >= 0x30000`) and non-empty
   feature names without breaking `TreeSet`/sorting consumers (`CheckinIntentOperation` NPE class).
4. `net:conn-jni-permission-safety` — `ConnectivityManager` queries (`getActiveNetwork`,
   `getNetworkCapabilities`, `registerNetworkCallback`/`unregisterNetworkCallback`) must succeed
   without `SecurityException` or native `OH_ConnJni` `ret=201` permission denials in hilog.
5. `am:foreground-half-timeout` — Cold-start path from `Application.onCreate` through
   `Activity.onResume` to first Choreographer frame must complete inside OH's 1800 ms
   foreground half-timeout budget (`westlake` #204).
6. `pm:split-apk-install-session` — `PackageInstaller.Session` must accept multiple staged split
   streams (`base.apk` + `config.arm64_v8a.apk`), report both via `getNames()`, and cleanly abandon
   the session without mutating installed apps.

Build with:

```bash
probes/compat-contracts/build.sh
```
