#!/usr/bin/env python3
"""l4_confidence.py -- Quantitative L1-L4 Cake Confidence Model for Westlake E2E Verification.

Implements the Westlake 4-layer validation cake theory:
  - Layer 1 (L1): Host, ABI, GMS D2, and ADR-0012 security invariants (base gate)
  - Layer 2 (L2): Framework & subsystem white-box contract suites (wire_core / full_core)
  - Layer 3 (L3): App lifecycle continuity (0 fatal crashes/tombstones, same-PID BG/FG, non-blank redraw)
  - Layer 4 (L4): Visual + OCR + Functional semantic oracle (empirical Precision/Recall/F1 + Wilson 95% LCB)

Fail-closed Cake Law:
  Higher-layer confidence CANNOT exceed a broken foundation. If L1 host/security fails
  (e.g. P0 security regression, stale zygote) or L2 has any contract failures, the overall
  cake confidence is strictly capped at <= 50.0% regardless of L4 scores.
"""
from __future__ import annotations

import math
from typing import Any

# Layer weights summing to 1.00 (L4 carries highest weight because false-pass resistance
# in real apps is the hardest verification gap, while L1-L3 enforce structural soundness).
CAKE_WEIGHTS: dict[str, float] = {
    "L1": 0.15,
    "L2": 0.15,
    "L3": 0.25,
    "L4": 0.45,
}


def wilson_lower_bound(successes: int, total: int, z: float = 1.959963984540054) -> float:
    """95% Wilson score lower confidence bound in [0.0, 1.0]."""
    if total <= 0:
        return 0.0
    p = max(0.0, min(1.0, successes / total))
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p + z2 / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return max(0.0, (center - margin) / denom)


def compute_confusion_metrics(
    *,
    tp: int,
    fp: int,
    tn: int,
    fn: int,
) -> dict[str, Any]:
    """Compute Precision, Recall, F1, Accuracy, False-Pass Rate, False-Kill Rate, and Wilson 95% LCB."""
    total = tp + fp + tn + fn
    pred_pos = tp + fp
    actual_pos = tp + fn
    actual_neg = tn + fp

    precision = (tp / pred_pos) if pred_pos > 0 else 0.0
    recall = (tp / actual_pos) if actual_pos > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    accuracy = ((tp + tn) / total) if total > 0 else 0.0
    specificity = (tn / actual_neg) if actual_neg > 0 else 1.0
    false_pass_rate = (fp / pred_pos) if pred_pos > 0 else 0.0
    false_kill_rate = (fn / actual_pos) if actual_pos > 0 else 0.0

    prec_lcb95 = wilson_lower_bound(tp, pred_pos)
    rec_lcb95 = wilson_lower_bound(tp, actual_pos)

    return {
        "total": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision * 100.0, 2),
        "recall": round(recall * 100.0, 2),
        "f1": round(f1 * 100.0, 2),
        "accuracy": round(accuracy * 100.0, 2),
        "specificity": round(specificity * 100.0, 2),
        "false_pass_rate": round(false_pass_rate * 100.0, 2),
        "false_kill_rate": round(false_kill_rate * 100.0, 2),
        "precision_wilson95_lcb": round(prec_lcb95 * 100.0, 2),
        "recall_wilson95_lcb": round(rec_lcb95 * 100.0, 2),
    }


def score_l1_layer(l1_card: dict[str, Any] | None) -> dict[str, Any]:
    """Score Layer 1 (Host, Wire Behavior, GMS D2, Security Audit) in [0.0, 1.0]."""
    if not l1_card:
        return {"score": 0.0, "passed": False, "detail": "L1 not executed"}
    checks = l1_card.get("checks") or {}
    if not checks:
        ok = bool(l1_card.get("passed") or l1_card.get("host_passed"))
        return {"score": 1.0 if ok else 0.0, "passed": ok, "detail": "boolean L1 summary"}
    required = ["probe_device", "probe_gms_d2", "security_audit"]
    if l1_card.get("l2_wired"):
        required.append("probe_behavior")
    passed_n = sum(1 for k in required if (checks.get(k) or {}).get("rc") == 0)
    sec_ok = (checks.get("security_audit") or {}).get("rc") == 0
    score = (passed_n / len(required)) if (required and sec_ok) else 0.0
    return {
        "score": round(score, 4),
        "passed": bool(sec_ok and passed_n == len(required)),
        "passed_checks": passed_n,
        "total_checks": len(required),
        "l2_wired": bool(l1_card.get("l2_wired")),
        "security_ok": sec_ok,
    }


def score_l2_layer(l2_card: dict[str, Any] | None) -> dict[str, Any]:
    """Score Layer 2 (Framework & Subsystem White-Box Contracts) in [0.0, 1.0]."""
    if not l2_card:
        return {"score": 0.0, "passed": False, "detail": "L2 not executed"}
    totals = l2_card.get("totals") or {}
    s_run = int(totals.get("suites_run") or 0)
    s_pass = int(totals.get("suites_passed") or 0)
    c_fail = int(totals.get("contracts_fail") or 0)
    c_pass = int(totals.get("contracts_pass") or 0)
    if s_run <= 0:
        return {"score": 0.0, "passed": False, "detail": "no L2 suites executed"}
    suite_ratio = s_pass / s_run
    contract_penalty = (c_pass / max(1, c_pass + c_fail)) if c_fail > 0 else 1.0
    score = suite_ratio * contract_penalty
    passed = bool(l2_card.get("passed")) and c_fail == 0 and s_pass == s_run
    return {
        "score": round(score, 4),
        "passed": passed,
        "suites_passed": s_pass,
        "suites_run": s_run,
        "contracts_pass": c_pass,
        "contracts_fail": c_fail,
    }


def score_l3_layer(
    *,
    apps_audited: int,
    lifecycle_integrity_passed: int,
) -> dict[str, Any]:
    """Score Layer 3 (Process/Lifecycle/Crash/Tombstone/BG-FG Integrity) in [0.0, 1.0]."""
    if apps_audited <= 0:
        return {"score": 0.0, "passed": False, "detail": "no L3 apps evaluated"}
    ratio = max(0.0, min(1.0, lifecycle_integrity_passed / apps_audited))
    return {
        "score": round(ratio, 4),
        "passed": ratio >= 0.95,
        "integrity_passed": lifecycle_integrity_passed,
        "apps_audited": apps_audited,
    }


def compute_cake_confidence(
    *,
    l1_score: float,
    l1_base_ok: bool,
    l2_score: float,
    l2_zero_fail: bool,
    l3_score: float,
    l4_confusion: dict[str, Any],
    target_pct: float = 95.0,
) -> dict[str, Any]:
    """Compute unified fail-closed L1-L4 Cake Confidence Score (0.0 .. 100.0%)."""
    s1 = max(0.0, min(1.0, float(l1_score)))
    s2 = max(0.0, min(1.0, float(l2_score)))
    s3 = max(0.0, min(1.0, float(l3_score)))

    l4_prec = float(l4_confusion.get("precision", 0.0)) / 100.0
    l4_rec = float(l4_confusion.get("recall", 0.0)) / 100.0
    l4_f1 = float(l4_confusion.get("f1", 0.0)) / 100.0
    s4 = max(0.0, min(1.0, l4_f1))

    raw_weighted = (
        CAKE_WEIGHTS["L1"] * s1
        + CAKE_WEIGHTS["L2"] * s2
        + CAKE_WEIGHTS["L3"] * s3
        + CAKE_WEIGHTS["L4"] * s4
    )

    # Fail-closed Cake Law: broken L1 or L2 foundation strictly caps total confidence at <= 50%
    base_gate_ok = bool(l1_base_ok and l2_zero_fail)
    capped_score = raw_weighted if base_gate_ok else min(raw_weighted, 0.50)
    cake_pct = round(capped_score * 100.0, 2)

    target_ratio = target_pct / 100.0
    meets_target = bool(
        base_gate_ok
        and s1 >= target_ratio
        and s2 >= target_ratio
        and s3 >= target_ratio
        and l4_prec >= target_ratio
        and l4_rec >= target_ratio
        and l4_f1 >= target_ratio
        and cake_pct >= target_pct
    )

    return {
        "cake_confidence_pct": cake_pct,
        "meets_target": meets_target,
        "target_pct": target_pct,
        "base_gate_ok": base_gate_ok,
        "layers": {
            "L1": {"weight": CAKE_WEIGHTS["L1"], "score_pct": round(s1 * 100.0, 2), "base_ok": l1_base_ok},
            "L2": {"weight": CAKE_WEIGHTS["L2"], "score_pct": round(s2 * 100.0, 2), "zero_fail": l2_zero_fail},
            "L3": {"weight": CAKE_WEIGHTS["L3"], "score_pct": round(s3 * 100.0, 2)},
            "L4": {
                "weight": CAKE_WEIGHTS["L4"],
                "score_pct": round(s4 * 100.0, 2),
                "precision_pct": l4_confusion.get("precision", 0.0),
                "recall_pct": l4_confusion.get("recall", 0.0),
                "f1_pct": l4_confusion.get("f1", 0.0),
                "precision_wilson95_lcb": l4_confusion.get("precision_wilson95_lcb", 0.0),
                "recall_wilson95_lcb": l4_confusion.get("recall_wilson95_lcb", 0.0),
            },
        },
        "l4_confusion": l4_confusion,
    }


def summarize_scorecard_confidence(apps: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize live L3+L4 oracle telemetry across a runner scorecard."""
    total = len(apps)
    pass_apps = [a for a in apps if str(a.get("verdict", "")).startswith("PASS_L4_")]
    ocr_audited = [a for a in apps if a.get("ocr_audit")]
    ocr_downgraded = [a for a in ocr_audited if (a.get("ocr_audit") or {}).get("downgrade_reason")]
    shimmer_caught = [
        a for a in ocr_downgraded
        if "shimmer" in str((a.get("ocr_audit") or {}).get("downgrade_reason") or "").lower()
    ]
    same_pid_pass = sum(
        1 for a in pass_apps
        if ((a.get("steps") or {}).get("bg_fg_return") or {}).get("same_pid") is True
    )
    non_blank_pass = sum(
        1 for a in pass_apps
        if ((a.get("steps") or {}).get("bg_fg_return") or {}).get("non_blank") is True
    )
    ocr_coverage = round((len(ocr_audited) / max(1, len(pass_apps) + len(ocr_downgraded))) * 100.0, 2)
    return {
        "total_apps": total,
        "pass_l4": len(pass_apps),
        "ocr_audited_candidates": len(ocr_audited),
        "ocr_downgraded": len(ocr_downgraded),
        "shimmer_downgraded": len(shimmer_caught),
        "ocr_coverage_pct": ocr_coverage,
        "l3_same_pid_pass_ratio_pct": round((same_pid_pass / max(1, len(pass_apps))) * 100.0, 2),
        "l3_non_blank_pass_ratio_pct": round((non_blank_pass / max(1, len(pass_apps))) * 100.0, 2),
    }


def summarize_failure_buckets(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Partition L4 journey outcomes into PASS / APP_WORKING_UI_SCRIPT_BLOCKED / EXTERNAL_GATE / PLATFORM_DEFECT."""
    import l4_oracles as _oracles

    buckets: dict[str, list[str]] = {
        "PASS": [],
        "APP_WORKING_UI_SCRIPT_BLOCKED": [],
        "EXTERNAL_GATE": [],
        "PLATFORM_DEFECT": [],
    }
    for row in rows or []:
        verdict = str(row.get("verdict") or "")
        detail = str(row.get("why") or "")
        label = str(row.get("journey") or row.get("package") or "unknown")
        b = _oracles.classify_failure_bucket(verdict, detail)
        buckets.setdefault(b, []).append(label)
    return {
        "counts": {k: len(v) for k, v in buckets.items()},
        "items": buckets,
        "platform_defect_count": len(buckets["PLATFORM_DEFECT"]),
        "ui_script_blocked_count": len(buckets["APP_WORKING_UI_SCRIPT_BLOCKED"]),
        "external_gate_count": len(buckets["EXTERNAL_GATE"]),
        "pass_count": len(buckets["PASS"]),
    }
