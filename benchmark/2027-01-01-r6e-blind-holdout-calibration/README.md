# r6e Predict-First Blind-Holdout Calibration Expansion (`40` Brand-New Unseen APKs, `OP6B19F8CEDF`, Westlake `r6c` v3)

Follows [benchmark/CONSOLIDATION_POLICY.md](../CONSOLIDATION_POLICY.md): **zero `.py` scripts**, only immutable frozen pre-install forecasts, observed receipts, calibration scorecards, and visually audited contact sheets.

## Independent Out-of-Sample Calibration Curve (`r6d` Runs 1–3 + `r6e` Runs 4–6 = `56` Unique Unseen APKs)

| Round | Cohort (Zero Overlap With L4 or Prior Rounds) | Frozen SHA-256 | Integrity | Launch Acc | Core Acc | Specificity (`TN/Neg`) | Verified Feature Acc | Key Findings |
|---|---|---|---:|---:|---:|---:|---:|---|
| `run4_balanced_18app` | 18 unseen APKs (11 PASS + 7 VPN/Acc/Alarm/Godot) | `26f317533ae2` | `PASS` | **88.89%** (16/18) | **66.67%** (5 TP, 7 TN, 6 FP) | **100.0%** (7/7) | **80.0%** | Pre-predicted `org.godotengine.editor.v3` crash (`TN`); 3 `<activity-alias>` apps launched cleanly; exposed 5 verifier edge cases + `uhabits` BG/FG PID respawn |
| `run5_independent_12app` | 12 brand-new unseen APKs (8 PASS + 4 Clock/File/Cardabase/RedMoon) | `00886f4772fa` | `PASS` | **100.0%** (12/12) | **75.0%** (5 TP, 4 TN, 3 FP) | **100.0%** (4/4) | **88.1%** | Pre-predicted `org.fossify.filemanager` `ActivityNotFoundException: MANAGE_ALL_FILES_ACCESS_PERMISSION` crash (`TN`); exposed dedicated `*widget` core rule + swipe-only intro carousel + Flutter minimal BG/FG tab bar |
| `run6_independent_10app` | 10 brand-new unseen APKs (7 PASS + 3 Accessibility) | `bd7f8760773f` | `PASS` | **100.0%** (10/10) | **90.0%** (6 TP, 3 TN, 1 FP) | **100.0%** (3/3) | **86.67%** | Hit **100% Launch / 90% Core / 100% Specificity / 0% FN** on completely uncontaminated out-of-sample cohort; single FP (`batterymonitor`) exposed missing `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` settings intent target |

## Offline Integrity Verification

```bash
for d in run4_balanced_18app run5_independent_12app run6_independent_10app; do
  python3 harness/westlake_gap/calibration_scorer.py \
    --forecasts "benchmark/2027-01-01-r6e-blind-holdout-calibration/$d/frozen_forecasts.json" \
    --observations "benchmark/2027-01-01-r6e-blind-holdout-calibration/$d/observations.json" \
    --out-json "/tmp/${d}_recheck.json" \
    --strict-integrity
done
```
