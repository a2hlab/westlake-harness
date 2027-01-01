# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `10`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 10 | 9 | 0 | 1 | 0 | **90.0%** | 90.0% | 10.0% | 59.58% |
| Core Functionality | 10 | 0 | 2 | 8 | 0 | **20.0%** | 0.0% | 100.0% | 5.67% |
| Verified Features (excl. 37 unverified) | 30 | 15 | 3 | 12 | 0 | **60.0%** | 55.56% | 44.44% | 42.32% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `com.github.ashutoshgngwr.noice` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.justdeax.composeStopwatch` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.exner.tools.meditationtimer` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `org.liberty.android.freeotpplus` | PREDICT_PASS | ACTUAL_FAIL | **FP** | PREDICT_PASS | ACTUAL_FAIL | **FP** | FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:dead_white_void; viewtree_present_but_pixels_anomalous(vt=7,kind=dead_white_void)) |
| `net.programmierecke.radiodroid2` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.flauschcode.broccoli` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `dev.lucanlm.antimine` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.aka.alarm` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `org.adaway` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |
| `com.calcitem.sanmill` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`com.github.ashutoshgngwr.noice`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.justdeax.composeStopwatch`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.exner.tools.meditationtimer`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`org.liberty.android.freeotpplus`** (`launch=FP`, `core=FP`): FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed ACTUAL_FAIL (visual_anomaly:dead_white_void; viewtree_present_but_pixels_anomalous(vt=7,kind=dead_white_void))
- **`net.programmierecke.radiodroid2`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.flauschcode.broccoli`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`dev.lucanlm.antimine`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`com.calcitem.sanmill`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
