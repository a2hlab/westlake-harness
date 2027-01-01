# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `10`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 10 | 10 | 0 | 0 | 0 | **100.0%** | 100.0% | 0.0% | 72.25% |
| Core Functionality | 10 | 5 | 2 | 3 | 0 | **70.0%** | 62.5% | 37.5% | 39.68% |
| Verified Features (excl. 32 unverified) | 35 | 25 | 3 | 7 | 0 | **80.0%** | 78.12% | 21.88% | 64.11% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `com.github.ashutoshgngwr.noice` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.justdeax.composeStopwatch` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.exner.tools.meditationtimer` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `org.liberty.android.freeotpplus` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `net.programmierecke.radiodroid2` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed) |
| `com.flauschcode.broccoli` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `dev.lucanlm.antimine` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.aka.alarm` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_FAIL | **TN** | core_unmuted_audio_failed |
| `org.adaway` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.calcitem.sanmill` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`com.justdeax.composeStopwatch`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.exner.tools.meditationtimer`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`net.programmierecke.radiodroid2`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (core_unmuted_audio_failed)
