# r6d Predict-First Blind-Holdout Calibration Evidence (`OP6B19F8CEDF`, Westlake `r6c` v3)

All evidence in this directory follows [benchmark/CONSOLIDATION_POLICY.md](../CONSOLIDATION_POLICY.md): **zero `.py` scripts**, only immutable frozen forecasts, observed receipts, calibration scorecards, and visually audited contact sheets.

## Summary Across 3 Immutable Calibration Rounds (`16` Unseen Standalone APKs, Zero Dev-Set Overlap)

| Round | Cohort | Frozen Forecast SHA-256 | Integrity | Launch Acc | Core Acc | Verified Feature Acc | Key Findings Exposed |
|---|---|---|---:|---:|---:|---:|---|
| `run1_dev_blind` | 10 unseen APKs (incl. `Noice 2.5.7`, `AdAway 6.1.4`, `Alarm`) | `a0dcd0d0fb40` | `PASS` | **90.0%** (9 TP, 1 FP) | **20.0%** (0 TP, 2 TN, 8 FP) | **60.0%** (15 TP, 3 TN, 12 FP; 37 unverified) | Exposed 3 real verifier bugs: `bounds` vs `x/y/w/h` ViewTree mismatch (`tapped=[]`), `FreeOTP+` minimal light-mode false-kill as `dead_white_void`, and generic `Welcome/SKIP` & `Changelog/OK` modal handling |
| `run2_verifier_calibrated` | Same 10 APKs, **same unmodified Run-1 frozen forecast** | `a0dcd0d0fb40` | `PASS` | **100.0%** (10 TP, 0 FP) | **70.0%** (5 TP, 2 TN, 3 FP) | **80.0%** (25 TP, 3 TN, 7 FP; 32 unverified) | `Noice` passed live 3-layer unmuted hardware audio (`SA 3009 + SA 3001 HPAE + MUSIC=1 > 0`, 2s sustained) with zero hardcoding; `AdAway` (`TN`) & `Alarm` (`TN`) matched; remaining 3 FPs exposed Jetpack Compose non-clickable wrappers (`composeStopwatch`, `meditationtimer`) and off-screen `ViewPager` nodes (`radiodroid2`) |
| `run3_independent_holdout` | **6 brand-new unseen APKs** (`breezyweather`, `fit_book`, `homerplayer2`, `jigsaw`, `suntimeswidget`, `binclockwidget`), frozen **before** Run 2 finished | `b89b9175c228` | `PASS` | **83.33%** (5 TP, 1 FP) | **66.67%** (3 TP, 1 TN, 2 FP) | **81.82%** (14 TP, 4 TN, 4 FP; 27 unverified) | **Caught a real unseen Westlake platform gap blind:** `io.gitlab.derjosef.jigsaw` (Godot 4) exited after `OH_IntentWantConverter [NO-EQUIV] START_INTENT_NOT_RESOLVED` on `android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION`! Also caught 8s -> 12s slow cold-start dark-mode settle (`breezyweather`). Both `manage_external_storage_intent` and `godot_engine` were subsequently added to `westlake_capabilities.json` & `predict_first.py` for future runs (Run 3 ledger kept strictly immutable). |

## Offline Integrity Verification

Anyone can re-verify cryptographic digests and temporal ordering (`frozen_at_utc <= trial_started_at_utc`) offline without a device:

```bash
for d in run1_dev_blind run2_verifier_calibrated run3_independent_holdout; do
  python3 harness/westlake_gap/calibration_scorer.py \
    --forecasts "benchmark/2027-01-01-r6d-blind-holdout-calibration/$d/frozen_forecasts.json" \
    --observations "benchmark/2027-01-01-r6d-blind-holdout-calibration/$d/observations.json" \
    --out-json "/tmp/${d}_recheck.json" \
    --strict-integrity
done
```
