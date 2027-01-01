# Predict-First Blind-Holdout Calibration (r6d)

## Motivation

Development-set pass rates on pre-scripted apps (e.g., 12 known apps with dedicated journey scripts) are useful regression gates, **not** out-of-sample predictors of whether an unseen Android APK will work on Westlake. They miss two classes of defects:

1. **Unseen platform gaps at startup or core feature boundaries** (e.g., `SplashScreen.OnExitAnimationListener` stalling `apps.r.calculator` on pre-r6b runtimes; `VpnService` / `su` root gaps blocking `AdAway` even though its UI launches cleanly; unbridged `AlarmManager` OS wakeups).
2. **Verifier false-PASSes** (e.g., hardware audio frames advancing while the system `MUSIC` stream is muted at `0/15`; launching an exported internal activity instead of the normal launcher entry; or ViewTree controls existing off-screen / behind full-screen overlays).

## Three-Stage Protocol

```text
  [1. Freeze Before Install]        [2. Blind Real-Device Run]        [3. Tamper-Checked Score]
  predict_first.py                  blind_holdout_verifier.py         calibration_scorer.py
  - Manifest + aapt2 + DEX scan     - Fresh bm install                - Verify forecast_sha256
  - Intersect westlake_capabilities - Launcher-only entry             - Verify apk_sha256 match
  - Seal forecast_sha256 + UTC      - Splash-stall + VT/pixel check   - Verify frozen_at <= started_at
                                    - Generic UI driver + dynamic tap - Emit Launch / Core / Feature
                                    - 3-layer unmuted audio / VPN       confusion matrices (TP/TN/FP/FN)
                                    - Same-PID BG/FG + clean uninstall  keeping UNVERIFIED separate!
```

## Key Modules

- [harness/westlake_gap/westlake_capabilities.json](../harness/westlake_gap/westlake_capabilities.json): Versioned, evidence-backed runtime capability truth table (`SUPPORTED` / `DEGRADED` / `UNSUPPORTED`) keyed by board build SHA-256.
- [harness/westlake_gap/predict_first.py](../harness/westlake_gap/predict_first.py): Pure-Python DEX string/type/method + manifest/ABI analyzer that freezes `forecast.json` **before** installing the APK (~0.3s/APK).
- [device/blind_holdout_verifier.py](../device/blind_holdout_verifier.py): Zero-per-app-hardcoding live board verifier enforcing strict launcher entry, splash-stall detection, ViewTree/pixel consistency, Jetpack Compose & Flutter OCR-box fallback interaction, 3-layer unmuted audio (`SA 3009` + `SA 3001 HPAE` + `hidumper -s 3009 -a -v` system `MUSIC` volume `> 0`), VPN/root probing, BG/FG same-PID survival, and clean uninstall.
- [harness/westlake_gap/calibration_scorer.py](../harness/westlake_gap/calibration_scorer.py): Cryptographic & temporal integrity checker + Confusion Matrix scorer (`TP`, `TN`, `FP`, `FN`, Precision, Recall, False-Pass Rate, Wilson 95% LCB).

## Usage

### 1. Freeze forecasts before touching the device

```bash
python3 harness/westlake_gap/predict_first.py \
  --profile westlake_r6c_v3_op6t \
  --apk /path/to/app1.apk \
  --apk /path/to/app2.apk \
  --out ./out/frozen_forecasts.json
```

### 2. Run zero-hardcoding blind verification on a live board

```bash
PYTHONPATH=harness:device python3 device/blind_holdout_verifier.py \
  --hdc hdc.exe \
  --serial <DEVICE_SERIAL> \
  --forecasts ./out/frozen_forecasts.json \
  --apk-map ./out/apk_map.json \
  --out ./out
```

### 3. Re-score offline with strict anti-tampering checks

```bash
python3 harness/westlake_gap/calibration_scorer.py \
  --forecasts ./out/frozen_forecasts.json \
  --observations ./out/observations.json \
  --out-json ./out/calibration_summary.json \
  --out-md ./out/CALIBRATION_REPORT.md \
  --strict-integrity
```
