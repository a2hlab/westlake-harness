# Predict-First Blind-Holdout Calibration Report

- **Apps Scored:** `12`
- **Predict-First Cryptographic & Temporal Integrity:** `PASS`

## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)

| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Launch & Progression | 12 | 12 | 0 | 0 | 0 | **100.0%** | 100.0% | 0.0% | 75.75% |
| Core Functionality | 12 | 5 | 4 | 3 | 0 | **75.0%** | 62.5% | 37.5% | 46.77% |
| Verified Features (excl. 57 unverified) | 42 | 26 | 11 | 5 | 0 | **88.1%** | 83.87% | 16.13% | 75.0% |

## Per-App Results

| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |
|---|---|---|---|---|---|---|---|
| `org.fossify.musicplayer` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `app.chompass` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.jiaqifeng.hacki` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (bg_fg_continuity_degraded) |
| `de.circle_dev.flux_news` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `de.nucleus.foss_warn` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `com.gdf.hema_timer` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `com.activitymanager` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_PASS | **TP** | ok |
| `cat.mvmike.minimalcalendarwidget` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_PASS | ACTUAL_DEGRADED | **FP** | FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded) |
| `org.fossify.clock` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `org.fossify.filemanager` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_FAIL | **TN** | crashed_during_interaction |
| `com.georgeyt9769.cardabase` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_DEGRADED | ACTUAL_DEGRADED | **TN** | core_capability_degraded |
| `com.jmstudios.redmoon` | PREDICT_PASS | ACTUAL_PASS | **TP** | PREDICT_FAIL | ACTUAL_FAIL | **TN** | core_vpn_or_root_unavailable_on_westlake |

## Mispredictions Requiring Predictor / Oracle Calibration

- **`com.jiaqifeng.hacki`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (bg_fg_continuity_degraded)
- **`de.nucleus.foss_warn`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
- **`cat.mvmike.minimalcalendarwidget`** (`launch=TP`, `core=FP`): FALSE_CONFIDENCE_CORE: predicted PASS but core observed ACTUAL_DEGRADED (core_capability_degraded)
