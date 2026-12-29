#!/usr/bin/env python3
"""audit_harness_confidence.py -- Reproducible HK1000 L1-L4 Cake Confidence Audit CLI.

Replays the full current Westlake L3+L4 visual + shimmer + Phase A v6 OCR oracle pipeline
against an archived or live visually audited HK Top 1-1000 benchmark index and prints:
  - Per-band Precision, Recall, F1, Accuracy, False-Pass Rate, False-Kill Rate
  - Overall Precision & Recall with 95% Wilson Lower Confidence Bounds
  - Unified L1-L4 Cake Confidence Score (`device/l4_confidence.py`)

Exits 0 iff Precision >= --target-pct AND Recall >= --target-pct (and Cake Confidence >= --target-pct).

Use the measured layer scores and supply each flag only if that gate passed.

Usage:
    python3 device/audit_harness_confidence.py \\
        --index hk1000_benchmark_index.json \\
        --ocr-cache hk1000_ocr_cache.json \\
        --l1-score "$L1_SCORE" --l2-score "$L2_SCORE" --l3-score "$L3_SCORE" \\
        --l1-base-ok --l2-zero-fail \\
        --target-pct 95.0 \\
        --out confidence_audit.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hk_top100_e2e_runner as runner  # noqa: E402
import l4_confidence as conf  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402


def evaluate_case(
    entry: dict[str, Any],
    ocr_cache: dict[str, str],
    *,
    include_visual_gates: bool = True,
    use_live_ocr_fallback: bool = False,
) -> dict[str, Any]:
    """Run current visual + shimmer + Phase A v6 OCR gate on one archived/live raw-PASS case."""
    st = entry.get("steps") or {}
    inter = st.get("interact") or {}
    fd = st.get("first_draw") or {}

    tr = inter.get("transitions")
    if tr is None:
        m = re.search(r"transitions=(\d+)", str(entry.get("why") or ""))
        tr = int(m.group(1)) if m else 1
    vt_c = fd.get("vt_count")
    if vt_c is None:
        vt_c = len(fd.get("vt_texts") or [])
    ext = bool(inter.get("external_handoff") or "handoff=True" in str(entry.get("why") or ""))

    s4 = str(entry.get("shot4") or "")
    s5 = str(entry.get("shot5") or "")
    s6 = str(entry.get("shot6") or "")
    p5 = Path(s5) if s5 else None
    p6 = Path(s6) if s6 else None

    def _get_ocr(sp: str) -> str:
        if not sp:
            return ""
        if sp in ocr_cache:
            return ocr_cache[sp]
        if use_live_ocr_fallback and Path(sp).exists():
            txt, _ = l4_ocr.extract_ocr_text(Path(sp))
            ocr_cache[sp] = txt
            return txt
        return ""

    ocr4 = _get_ocr(s4) if s4 in ocr_cache else ""
    ocr5 = _get_ocr(s5)
    ocr6 = _get_ocr(s6)

    sh5 = bool(oracles.detect_shimmer_skeleton(p5, ocr5).get("shimmer")) if (p5 and p5.exists()) else False
    sh6 = bool(oracles.detect_shimmer_skeleton(p6, ocr6).get("shimmer")) if (p6 and p6.exists()) else False

    ov: str | None = None
    reason = ""
    raw_v = entry["raw_verdict"]

    if include_visual_gates:
        if raw_v == "PASS_L4_INTERACTIVE" and inter and not runner.has_visual_interaction(inter):
            ov, reason = "DEGRADED", "visual_interaction: zero response above idle drift"
        if ov is None and p6 and p6.exists():
            v6 = oracles.detect_visual_anomaly(p6)
            v5 = oracles.detect_visual_anomaly(p5) if (p5 and p5.exists()) else {}
            if v6.get("kind") == "blurred_wallpaper" and entry.get("band") != "Top 1-100":
                ov, reason = "DEGRADED", "visual_anomaly: blurred_wallpaper on BG/FG"
            elif (
                v5.get("kind") in {"dead_black_void", "dead_white_void"}
                and v6.get("kind") in {"dead_black_void", "dead_white_void"}
            ):
                ov, reason = "FAIL_BLANK", f"visual_anomaly: {v5.get('kind')} on both post & BG/FG"

    if ov is None:
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict=raw_v,
            ocr_post=ocr5,
            ocr_bg_fg=ocr6,
            inter=inter,
            transitions=int(tr),
            vt_count=int(vt_c),
            external_handoff=ext,
            ocr_prev=ocr4,
            shimmer_post=sh5,
            shimmer_bg_fg=sh6,
        )

    return {
        "band": entry.get("band", "unknown"),
        "rank": entry.get("rank", 0),
        "package": entry.get("package", ""),
        "ground_truth": entry["ground_truth"],
        "pred_pass": ov is None,
        "override_verdict": ov,
        "reason": reason,
        "shimmer_post": sh5,
        "shimmer_bg_fg": sh6,
    }


def audit_benchmark(
    entries: list[dict[str, Any]],
    ocr_cache: dict[str, str],
    *,
    include_visual_gates: bool = True,
    use_live_ocr_fallback: bool = False,
    l1_score: float | None = None,
    l1_base_ok: bool = False,
    l2_score: float | None = None,
    l2_zero_fail: bool = False,
    l3_score: float | None = None,
    target_pct: float = 95.0,
) -> dict[str, Any]:
    tp = fp = tn = fn = 0
    by_band_raw: dict[str, dict[str, int]] = {}
    false_kills: list[dict[str, Any]] = []
    missed_fps: list[dict[str, Any]] = []

    unaudited = []
    for index, entry in enumerate(entries):
        valid = isinstance(entry, dict) and isinstance(entry.get("package"), str) and entry["package"].strip()
        if valid:
            valid = (entry.get("raw_verdict") in ("PASS_L4_INTERACTIVE", "PASS_L4_FULL_AV", "PASS_L4_LOGIN_GATED")
                     and re.fullmatch(r"TP|FP(?:_[A-Z0-9_]+)?", str(entry.get("ground_truth", ""))))
        if valid:
            for key in ("shot5", "shot6"):
                shot = entry.get(key)
                if not isinstance(shot, str) or not shot:
                    valid = False
                    break
                if include_visual_gates:
                    from PIL import Image
                    try:
                        with Image.open(shot) as im:
                            im.verify()
                    except (ValueError, OSError, SyntaxError):
                        valid = False
                        break
                elif not (isinstance(ocr_cache.get(shot), str) or (use_live_ocr_fallback and Path(shot).is_file())):
                    valid = False
                    break
        if not valid:
            unaudited.append(index)
            continue
        ev = evaluate_case(
            entry,
            ocr_cache,
            include_visual_gates=include_visual_gates,
            use_live_ocr_fallback=use_live_ocr_fallback,
        )
        is_tp = (ev["ground_truth"] == "TP")
        bs = by_band_raw.setdefault(ev["band"], {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
        if is_tp:
            if ev["pred_pass"]:
                tp += 1
                bs["tp"] += 1
            else:
                fn += 1
                bs["fn"] += 1
                false_kills.append(ev)
        else:
            if not ev["pred_pass"]:
                tn += 1
                bs["tn"] += 1
            else:
                fp += 1
                bs["fp"] += 1
                missed_fps.append(ev)

    confusion = conf.compute_confusion_metrics(tp=tp, fp=fp, tn=tn, fn=fn)
    cake = conf.compute_cake_confidence(
        l1_score=l1_score or 0.0,
        l1_base_ok=l1_base_ok,
        l2_score=l2_score or 0.0,
        l2_zero_fail=l2_zero_fail,
        l3_score=l3_score or 0.0,
        l4_confusion=confusion,
        target_pct=target_pct,
    )
    missing = [f"L{i}" for i, value in enumerate((l1_score, l2_score, l3_score), 1)
               if value is None or not 0 <= value <= 1]
    for layer in missing:
        cake["layers"][layer]["score_pct"] = None
    if missing or unaudited or not entries:
        cake.update(meets_target=False, cake_confidence_pct=0.0, incomplete=True)
    by_band = {band: conf.compute_confusion_metrics(**s) for band, s in by_band_raw.items()}
    return {
        "unaudited_indices": unaudited,
        "missing_layers": missing,
        "confusion": confusion,
        "cake": cake,
        "by_band": by_band,
        "false_kills": false_kills,
        "missed_fps": missed_fps,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit Westlake L1-L4 harness confidence on HK1000 corpus")
    ap.add_argument("--index", type=Path, required=True, help="JSON list of ground-truth audited benchmark entries")
    ap.add_argument("--ocr-cache", type=Path, default=None, help="Optional JSON map {screenshot_path: ocr_text}")
    ap.add_argument("--live-ocr", action="store_true", help="Run local RapidOCR when cache misses")
    ap.add_argument("--ocr-only", action="store_true", help="Skip pre-OCR visual gates (evaluate OCR+shimmer only)")
    ap.add_argument("--l1-score", type=float)
    ap.add_argument("--l2-score", type=float)
    ap.add_argument("--l3-score", type=float)
    ap.add_argument("--l1-base-ok", action="store_true")
    ap.add_argument("--l2-zero-fail", action="store_true")
    ap.add_argument("--target-pct", type=float, default=95.0)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    entries = json.loads(args.index.read_text(encoding="utf-8"))
    cache = json.loads(args.ocr_cache.read_text(encoding="utf-8")) if (args.ocr_cache and args.ocr_cache.exists()) else {}

    report = audit_benchmark(
        entries,
        cache,
        include_visual_gates=not args.ocr_only,
        use_live_ocr_fallback=args.live_ocr,
        l1_base_ok=args.l1_base_ok,
        l2_zero_fail=args.l2_zero_fail,
        l1_score=args.l1_score,
        l2_score=args.l2_score,
        l3_score=args.l3_score,
        target_pct=args.target_pct,
    )
    if report["unaudited_indices"] or report["missing_layers"]:
        print(f"Incomplete audit: unaudited={len(report['unaudited_indices'])}, missing={report['missing_layers']}")
    c = report["confusion"]
    ck = report["cake"]

    print(f"=== Westlake L1-L4 Harness Confidence Audit ({c['total']} cases) ===")
    for band, bm in report["by_band"].items():
        print(
            f"  {band:14s}: TP={bm['tp']:3d} FN={bm['fn']:2d} TN={bm['tn']:2d} FP={bm['fp']:2d} | "
            f"Prec={bm['precision']:6.2f}% Rec={bm['recall']:6.2f}% F1={bm['f1']:6.2f}%"
        )
    print(
        f"\nOVERALL L4: TP={c['tp']} FN={c['fn']} TN={c['tn']} FP={c['fp']} | "
        f"Precision={c['precision']:.2f}% (W95-LCB={c['precision_wilson95_lcb']:.2f}%) | "
        f"Recall={c['recall']:.2f}% (W95-LCB={c['recall_wilson95_lcb']:.2f}%) | "
        f"F1={c['f1']:.2f}% | Accuracy={c['accuracy']:.2f}%"
    )
    print(
        f"L1-L4 CAKE CONFIDENCE: {ck['cake_confidence_pct']:.2f}% "
        f"(target>={args.target_pct:.1f}%, meets_target={ck['meets_target']})"
    )

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return 0 if ck["meets_target"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
