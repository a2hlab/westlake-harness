# r6h Audio Anti-Spoofing Corroboration + Independent Blind Holdout Run 7 (`12` Unseen APKs, `OP6B19F8CEDF`, Westlake `r6g`)

Follows [benchmark/CONSOLIDATION_POLICY.md](../CONSOLIDATION_POLICY.md): **zero `.py` scripts**, only immutable frozen pre-install forecasts, observed receipts, calibration scorecards, and visually audited contact sheets.

## Run 7 Out-of-Sample Result (`westlake_r6g_op6t`, JAR `15df08056c4e...`)

| Round | Cohort (Zero Overlap With L4 or Runs 1–6) | Frozen SHA-256 | Integrity | Launch Acc | Core Acc | Pred-Neg Precision (`TN/(TN+FN)`) | Verified Feature Acc | Key Findings |
|---|---|---|---:|---:|---:|---:|---:|---|
| `run7_r6g_independent` | 12 brand-new unseen APKs (7 PASS + 2 Clock/Editor DEGRADED + 3 VPN/Root/Acc FAIL) | `ff615fee9f2b` | `PASS` | **91.67%** (11/12) | **83.33%** (5 TP, 5 TN, 2 FP, 0 FN) | **100.0%** (5/5) | **85.37%** (35/41) | `0/12` `GraphicsStats` NPEs on `r6g`; live `r6h` audio continuity verified on `doorsofdoom` (`stream_id=[100670]`, `120,000` ALSA `hw_frames` in `2.515s` @ `48kHz`, unmuted `vol=1`); caught 2 genuine Westlake audio runtime bugs blind (`OH_AudioFlinger::createTrack` rejects `rate=0` crashing `musekit`; `SoundPool::Sound::doLoad` fails across all 15 sounds in `soothingloop` + SFX in `doorsofdoom`) |

## Cumulative Out-of-Sample Calibration Across `Runs 2–7` (`68` Strictly Pairwise-Disjoint Unseen APKs)

- **Launch Accuracy:** **94.12%** (`64/68`, `0 FN`)
- **Core Accuracy:** **75.00%** (`51/68`, `29 TP, 22 TN, 17 FP, 0 FN`)
- **Predicted-Negative Precision:** **100.00%** (`22/22 TN`, `0 FN`)
- **Verified Feature Accuracy:** **83.33%** (`200/240`)

## Offline Integrity Verification

```bash
python3 harness/westlake_gap/calibration_scorer.py \
  --forecasts benchmark/2027-01-02-r6h-blind-holdout-calibration/run7_r6g_independent/frozen_forecasts.json \
  --observations benchmark/2027-01-02-r6h-blind-holdout-calibration/run7_r6g_independent/observations.json \
  --out-json /tmp/run7_recheck.json \
  --strict-integrity
```
