# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `12`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 12 | 11 | 0 | 1 | 0 | **91.67%** | 91.67% | 8.33% | 64.61% |
| Core Functionality | 12 | 5 | 5 | 2 | 0 | **83.33%** | 71.43% | 28.57% | 55.2% |
| Verified Features (excl. 34 unverified) | 41 | 27 | 8 | 6 | 0 | **85.37%** | 81.82% | 18.18% | 71.56% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `com.notcvnt.rknhardering` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `app.clauncher` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_accessibility_or_dpm_unavailable_on_westlake |
| `com.dijia1124.plusplusbattery` | PREDICT_PASS | ACTUAL_FAIL | **FP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:blank_low_stddev; empty_viewtree_and_empty_pixels) |
| `com.bnyro.clock` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `org.billthefarmer.editor` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `ie.delilahsthings.soothingloop` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.kwasow.musekit` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (crashed_during_interaction) |
| `com.github.gotify` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `org.fossify.contacts` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `be.digitalia.fosdem` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.apps.adrcotfas.goodtime` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.github.msx80.doorsofdoom` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`com.dijia1124.plusplusbattery`** (`launch=FP`, `core=TN`): FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:blank_low_stddev; empty_viewtree_and_empty_pixels)
- **`ie.delilahsthings.soothingloop`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.kwasow.musekit`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (crashed_during_interaction)
