# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `6`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 6 | 5 | 0 | 1 | 0 | **83.33%** | 83.33% | 16.67% | 43.65% |
| Core Functionality | 6 | 3 | 1 | 2 | 0 | **66.67%** | 60.0% | 40.0% | 30.0% |
| Verified Features (excl. 27 unverified) | 22 | 14 | 4 | 4 | 0 | **81.82%** | 77.78% | 22.22% | 61.48% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `org.breezyweather` | PREDICT_PASS | ACTUAL_FAIL | **FP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (blank_or_anomalous_launch(blurred_wallpaper); visual_anomaly:dead_black_void) |
| `com.presley.fit_book` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.studio4plus.homerplayer2` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `io.gitlab.derjosef.jigsaw` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (crashed_during_interaction) |
| `com.forrestguice.suntimeswidget` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `fr.shiningcat.binclockwidget` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`org.breezyweather`** (`launch=FP`, `core=FP`): FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (blank_or_anomalous_launch(blurred_wallpaper); visual_anomaly:dead_black_void)
- **`io.gitlab.derjosef.jigsaw`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_FAIL (crashed_during_interaction)
