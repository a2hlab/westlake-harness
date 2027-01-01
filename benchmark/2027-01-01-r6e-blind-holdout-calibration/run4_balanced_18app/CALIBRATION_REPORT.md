# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `18`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 18 | 16 | 0 | 2 | 0 | **88.89%** | 88.89% | 11.11% | 67.2% |
| Core Functionality | 18 | 5 | 7 | 6 | 0 | **66.67%** | 45.45% | 54.55% | 43.75% |
| Verified Features (excl. 67 unverified) | 70 | 39 | 17 | 14 | 0 | **80.0%** | 73.58% | 26.42% | 69.18% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `org.fossify.notes` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `org.fossify.calendar` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `org.isoron.uhabits` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (bg_fg_continuity_degraded) |
| `com.baly_groceries_tracker.app` | PREDICT_PASS | ACTUAL_FAIL | **FP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (stuck_on_splash(vt=0->0,words=2->2,std=21.2)) |
| `com.presley.flexify` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.michaeltroger.gruenerpass` | PREDICT_PASS | ACTUAL_FAIL | **FP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:blurred_wallpaper) |
| `com.freetime.geoweather` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.networkscanner.app` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.prangesoftwaresolutions.audioanchor` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed) |
| `org.joinmastodon.android` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.armanmaurya.internetradio` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed) |
| `app.intra` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.celzero.bravedns` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.socks5` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.activitytrace` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_accessibility_or_dpm_unavailable_on_westlake |
| `io.github.muntashirakon.AppManager` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.dsalmun.luxalarm` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `org.godotengine.editor.v3` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_FAIL | **TN** | crashed_during_interaction |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`org.isoron.uhabits`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (bg_fg_continuity_degraded)
- **`com.baly_groceries_tracker.app`** (`launch=FP`, `core=FP`): FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (stuck_on_splash(vt=0->0,words=2->2,std=21.2))
- **`com.michaeltroger.gruenerpass`** (`launch=FP`, `core=FP`): FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:blurred_wallpaper)
- **`com.freetime.geoweather`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.prangesoftwaresolutions.audioanchor`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed)
- **`com.armanmaurya.internetradio`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed)
