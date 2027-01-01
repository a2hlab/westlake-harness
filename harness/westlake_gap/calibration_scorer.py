#!/usr/bin/env python3
"""calibration_scorer.py -- Immutable Predict-First vs Real-Device Blind-Holdout Scorer.

Scores a frozen `forecast.json` against real-device `observation.json` receipts with strict
anti-tampering integrity checks:
  1. Verifies cryptographic `forecast_sha256` integrity (forecast unaltered after freezing).
  2. Verifies `apk_sha256` match between forecast and actually-installed APK.
  3. Verifies temporal ordering: `forecast.frozen_at_utc <= observation.trial_started_at_utc`
     (guarantees the prediction was locked BEFORE touching the board).
  4. Verifies `runtime_jar_sha256` match when recorded on both sides.

Reports honest Blind-Holdout Calibration Metrics (never confusing dev-set pass rate with
out-of-sample prediction accuracy):
  - Launch & Progression Confusion Matrix (TP, TN, FP, FN, Accuracy, Precision, Recall, FPR, Wilson 95% LCB)
  - Core Capability Confusion Matrix (PASS vs DEGRADED/FAIL)
  - Per-Feature Calibration Matrix (explicitly keeping UNVERIFIED separate from PASS!)
  - Per-App Misprediction Attribution (exact FP/FN diagnosis)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import predict_first as pf  # noqa: E402


ACTUAL_PASS = "ACTUAL_PASS"
ACTUAL_DEGRADED = "ACTUAL_DEGRADED"
ACTUAL_FAIL = "ACTUAL_FAIL"
ACTUAL_UNVERIFIED = "ACTUAL_UNVERIFIED"


def wilson_lower_bound(successes: int, total: int, z: float = 1.959963984540054) -> float:
    if total <= 0:
        return 0.0
    p = max(0.0, min(1.0, successes / total))
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p + z2 / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return max(0.0, (center - margin) / denom)


def _confusion_summary(tp: int, tn: int, fp: int, fn: int) -> dict[str, Any]:
    total = tp + tn + fp + fn
    pred_pos = tp + fp
    actual_pos = tp + fn
    actual_neg = tn + fp
    acc = (tp + tn) / total if total else 0.0
    prec = tp / pred_pos if pred_pos else 0.0
    rec = tp / actual_pos if actual_pos else 0.0
    fpr = fp / pred_pos if pred_pos else 0.0
    far = fn / actual_pos if actual_pos else 0.0
    spec = tn / actual_neg if actual_neg else 1.0
    return {
        "total": total,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "accuracy_pct": round(acc * 100.0, 2),
        "precision_pct": round(prec * 100.0, 2),
        "recall_pct": round(rec * 100.0, 2),
        "specificity_pct": round(spec * 100.0, 2),
        "false_pass_rate_pct": round(fpr * 100.0, 2),
        "false_alarm_rate_pct": round(far * 100.0, 2),
        "accuracy_wilson95_lcb_pct": round(wilson_lower_bound(tp + tn, total) * 100.0, 2),
        "precision_wilson95_lcb_pct": round(wilson_lower_bound(tp, pred_pos) * 100.0, 2),
    }


def _classify_cell(pred_positive: bool, actual_positive: bool) -> str:
    if pred_positive and actual_positive:
        return "TP"
    if (not pred_positive) and (not actual_positive):
        return "TN"
    if pred_positive and (not actual_positive):
        return "FP"
    return "FN"


def verify_pair_integrity(forecast: dict[str, Any], observation: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify cryptographic, APK-identity, runtime-identity, and temporal Predict-First invariants."""
    errors: list[str] = []
    if not pf.verify_forecast_digest(forecast):
        errors.append("forecast_sha256_invalid")

    f_apk = str(forecast.get("apk_sha256") or "")
    o_apk = str(observation.get("apk_sha256") or "")
    if not f_apk or f_apk != o_apk:
        errors.append(f"apk_sha256_mismatch:forecast={f_apk[:12]}:obs={o_apk[:12]}")

    f_ts = str(forecast.get("frozen_at_utc") or "")
    o_ts = str(observation.get("trial_started_at_utc") or "")
    if not f_ts or not o_ts:
        errors.append("missing_timestamp_for_temporal_order")
    elif f_ts > o_ts:
        errors.append(f"forecast_not_before_trial:frozen={f_ts}>started={o_ts}")

    f_jar = str(forecast.get("runtime_jar_sha256") or "")
    o_jar = str(observation.get("runtime_jar_sha256") or "")
    if f_jar and o_jar and f_jar != o_jar:
        errors.append(f"runtime_jar_mismatch:forecast={f_jar[:12]}:obs={o_jar[:12]}")

    return (len(errors) == 0, errors)


def score_pair(forecast: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    """Score one frozen forecast against its real-device observation."""
    integrity_ok, integrity_errors = verify_pair_integrity(forecast, observation)

    pred_launch_ok = forecast.get("overall_launch_prediction") == pf.PREDICT_PASS
    obs_launch_ok = observation.get("observed_launch_verdict") == ACTUAL_PASS
    launch_cell = _classify_cell(pred_launch_ok, obs_launch_ok)

    pred_core_ok = forecast.get("overall_core_prediction") == pf.PREDICT_PASS
    obs_core_ok = observation.get("observed_core_verdict") == ACTUAL_PASS
    core_cell = _classify_cell(pred_core_ok, obs_core_ok)

    # Per-feature comparison (strictly separating UNVERIFIED from PASS/FAIL)
    feat_rows: dict[str, dict[str, Any]] = {}
    f_feats = forecast.get("feature_predictions") or {}
    o_feats = observation.get("observed_features") or {}
    all_feat_keys = sorted(set(f_feats.keys()) | set(o_feats.keys()))
    for fk in all_feat_keys:
        f_pred = (f_feats.get(fk) or {}).get("prediction", "NOT_PREDICTED")
        o_val = (o_feats.get(fk) or {}).get("outcome", ACTUAL_UNVERIFIED)
        if f_pred == "NOT_PREDICTED" or o_val == ACTUAL_UNVERIFIED:
            cell = "UNVERIFIED"
        else:
            cell = _classify_cell(f_pred == pf.PREDICT_PASS, o_val == ACTUAL_PASS)
        feat_rows[fk] = {
            "predicted": f_pred,
            "observed": o_val,
            "cell": cell,
            "detail": (o_feats.get(fk) or {}).get("detail", ""),
        }

    diagnosis = ""
    if launch_cell == "FP":
        diagnosis = f"FALSE_CONFIDENCE_LAUNCH: predicted PASS but device observed {observation.get('observed_launch_verdict')} ({observation.get('why', '')})"
    elif launch_cell == "FN":
        diagnosis = f"FALSE_ALARM_LAUNCH: predicted FAIL ({forecast.get('startup_blockers')}) but device launched cleanly"
    elif core_cell == "FP":
        diagnosis = f"FALSE_CONFIDENCE_CORE: predicted PASS but core observed {observation.get('observed_core_verdict')} ({observation.get('why', '')})"
    elif core_cell == "FN":
        diagnosis = f"FALSE_ALARM_CORE: predicted {forecast.get('overall_core_prediction')} ({forecast.get('core_blockers') + forecast.get('degraded_features')}) but device core passed"

    return {
        "package": forecast.get("package") or observation.get("package"),
        "version_name": forecast.get("version_name") or observation.get("version_name", ""),
        "apk_sha256": forecast.get("apk_sha256", ""),
        "forecast_sha256": forecast.get("forecast_sha256", ""),
        "integrity_ok": integrity_ok,
        "integrity_errors": integrity_errors,
        "predicted_launch": forecast.get("overall_launch_prediction"),
        "observed_launch": observation.get("observed_launch_verdict"),
        "launch_cell": launch_cell,
        "predicted_core": forecast.get("overall_core_prediction"),
        "observed_core": observation.get("observed_core_verdict"),
        "core_cell": core_cell,
        "predicted_blockers": forecast.get("startup_blockers", []) + forecast.get("core_blockers", []),
        "predicted_degraded": forecast.get("degraded_features", []),
        "observed_why": observation.get("why", ""),
        "feature_matrix": feat_rows,
        "diagnosis": diagnosis,
    }


def score_cohort(
    forecasts: list[dict[str, Any]],
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Score a complete blind-holdout cohort of frozen forecasts vs real-device observations."""
    obs_by_sha = {str(o.get("apk_sha256")): o for o in observations if o.get("apk_sha256")}
    obs_by_pkg = {str(o.get("package")): o for o in observations if o.get("package")}

    rows: list[dict[str, Any]] = []
    l_cnt = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
    c_cnt = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
    f_cnt = {"TP": 0, "TN": 0, "FP": 0, "FN": 0, "UNVERIFIED": 0}
    integrity_failures: list[str] = []

    for fc in forecasts:
        obs = obs_by_sha.get(str(fc.get("apk_sha256"))) or obs_by_pkg.get(str(fc.get("package")))
        if obs is None:
            integrity_failures.append(f"missing_observation:{fc.get('package')}")
            continue
        row = score_pair(fc, obs)
        rows.append(row)
        if not row["integrity_ok"]:
            integrity_failures.append(f"{row['package']}:{','.join(row['integrity_errors'])}")
        l_cnt[row["launch_cell"]] += 1
        c_cnt[row["core_cell"]] += 1
        for fmeta in row["feature_matrix"].values():
            f_cnt[fmeta["cell"]] = f_cnt.get(fmeta["cell"], 0) + 1

    launch_metrics = _confusion_summary(l_cnt["TP"], l_cnt["TN"], l_cnt["FP"], l_cnt["FN"])
    core_metrics = _confusion_summary(c_cnt["TP"], c_cnt["TN"], c_cnt["FP"], c_cnt["FN"])
    feat_metrics = _confusion_summary(f_cnt["TP"], f_cnt["TN"], f_cnt["FP"], f_cnt["FN"])
    feat_metrics["unverified_count"] = f_cnt["UNVERIFIED"]

    mispredictions = [r for r in rows if r["launch_cell"] in ("FP", "FN") or r["core_cell"] in ("FP", "FN")]

    return {
        "schema_version": "westlake-blind-holdout-calibration/v1",
        "apps_scored": len(rows),
        "integrity_all_ok": len(integrity_failures) == 0 and len(rows) > 0,
        "integrity_failures": integrity_failures,
        "launch_calibration": launch_metrics,
        "core_calibration": core_metrics,
        "feature_calibration": feat_metrics,
        "misprediction_count": len(mispredictions),
        "mispredictions": [
            {"package": r["package"], "launch_cell": r["launch_cell"], "core_cell": r["core_cell"], "diagnosis": r["diagnosis"]}
            for r in mispredictions
        ],
        "rows": rows,
    }


def render_markdown_report(summary: dict[str, Any], title: str = "Predict-First Blind-Holdout Calibration Report") -> str:
    lc = summary["launch_calibration"]
    cc = summary["core_calibration"]
    fc = summary["feature_calibration"]
    lines = [
        f"# {title}",
        "",
        f"- **Apps Scored:** `{summary['apps_scored']}`",
        f"- **Predict-First Cryptographic & Temporal Integrity:** `{'PASS' if summary['integrity_all_ok'] else 'FAIL'}`",
        "",
        "## Calibration Summary (Frozen Pre-Install Forecasts vs Real-Device Observations)",
        "",
        "| Axis | Total | TP | TN | FP (False Confidence) | FN (False Alarm) | Accuracy | Precision | False-Pass Rate | Wilson 95% Acc LCB |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| Launch & Progression | {lc['total']} | {lc['tp']} | {lc['tn']} | {lc['fp']} | {lc['fn']} | **{lc['accuracy_pct']}%** | {lc['precision_pct']}% | {lc['false_pass_rate_pct']}% | {lc['accuracy_wilson95_lcb_pct']}% |",
        f"| Core Functionality | {cc['total']} | {cc['tp']} | {cc['tn']} | {cc['fp']} | {cc['fn']} | **{cc['accuracy_pct']}%** | {cc['precision_pct']}% | {cc['false_pass_rate_pct']}% | {cc['accuracy_wilson95_lcb_pct']}% |",
        f"| Verified Features (excl. {fc['unverified_count']} unverified) | {fc['total']} | {fc['tp']} | {fc['tn']} | {fc['fp']} | {fc['fn']} | **{fc['accuracy_pct']}%** | {fc['precision_pct']}% | {fc['false_pass_rate_pct']}% | {fc['accuracy_wilson95_lcb_pct']}% |",
        "",
        "## Per-App Results",
        "",
        "| Package | Pred Launch | Obs Launch | Launch Cell | Pred Core | Obs Core | Core Cell | Notes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in summary["rows"]:
        note = r["diagnosis"] or r["observed_why"][:80]
        lines.append(
            f"| `{r['package']}` | {r['predicted_launch']} | {r['observed_launch']} | **{r['launch_cell']}** "
            f"| {r['predicted_core']} | {r['observed_core']} | **{r['core_cell']}** | {note} |"
        )
    if summary["mispredictions"]:
        lines += ["", "## Mispredictions Requiring Predictor / Oracle Calibration", ""]
        for m in summary["mispredictions"]:
            lines.append(f"- **`{m['package']}`** (`launch={m['launch_cell']}`, `core={m['core_cell']}`): {m['diagnosis']}")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Score frozen Predict-First forecasts against real-device observations.")
    ap.add_argument("--forecasts", required=True, type=Path, help="Frozen forecast JSON (single or cohort)")
    ap.add_argument("--observations", required=True, type=Path, help="Observations JSON (list or {observations: [...]})")
    ap.add_argument("--out-json", type=Path, required=True)
    ap.add_argument("--out-md", type=Path)
    ap.add_argument("--strict-integrity", action="store_true", help="Exit non-zero if any tamper/temporal check fails")
    args = ap.parse_args()

    f_raw = json.loads(args.forecasts.read_text(encoding="utf-8"))
    forecasts = f_raw["forecasts"] if isinstance(f_raw, dict) and "forecasts" in f_raw else (f_raw if isinstance(f_raw, list) else [f_raw])
    o_raw = json.loads(args.observations.read_text(encoding="utf-8"))
    observations = o_raw["observations"] if isinstance(o_raw, dict) and "observations" in o_raw else (o_raw if isinstance(o_raw, list) else [o_raw])

    summary = score_cohort(forecasts, observations)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.out_md:
        args.out_md.write_text(render_markdown_report(summary), encoding="utf-8")

    lc = summary["launch_calibration"]
    cc = summary["core_calibration"]
    print(
        f"SCORED {summary['apps_scored']} apps | integrity={summary['integrity_all_ok']} | "
        f"launch_acc={lc['accuracy_pct']}% (TP={lc['tp']} TN={lc['tn']} FP={lc['fp']} FN={lc['fn']}) | "
        f"core_acc={cc['accuracy_pct']}% (TP={cc['tp']} TN={cc['tn']} FP={cc['fp']} FN={cc['fn']})"
    )
    if args.strict_integrity and not summary["integrity_all_ok"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
