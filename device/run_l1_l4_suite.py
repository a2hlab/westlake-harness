#!/usr/bin/env python3
"""run_l1_l4_suite.py -- Unified Westlake v2 L1 -> L2 -> L3 -> L4 Validation Orchestrator.

Runs all four validation tiers in one reproducible command and writes a single
machine-readable scorecard (`l1_l4_scorecard.json`) plus Markdown report
(`L1_L4_REPORT.md`):

  - L1 (Host & Infrastructure):
      * probe-device   (host services, zygote, binder, selinux, props)
      * probe-behavior (wire contract: audio/GL/AVCodec/stutter/lifecycle)
      * probe-gms-d2   (GMS D2 param/prop/RDB/3-layer symbols/triad/shared-UID)
      * security_audit (ADR-0012 privilege boundaries, P0=0 gate)
  - L2 (Framework & Subsystem Contracts):
      * Installs & runs OH7 white-box contract APKs from `probes/<suite>/out/*-probe.apk`
        and parses PASS / ABSENT / FAIL contract lines from hilog (plus optional dEQP).
  - L3 (HK1000 Batch Launch, Render, ViewTree & Stability Gate):
      * Runs `device/hk1000_journey.py` across a selected HK1000 matrix set
        (`dual_device_25`, `op8t_bonus_5`, `op8t_hk_wave2_25`).
  - L4 (Deep App-Specific End-to-End Functional Journeys):
      * Runs `device/l4_functional_journeys.py` across 16–17 HK1000 flagship apps
        (local H.264+AAC playback, live ETA transit, GL map pan, calculator compute oracle,
        stopwatch tick, WebView HTTPS browsing via hw-keyboard, HK news article reading,
        HK gov civic app, travel/OTA flows, local DB CRUD, 3D Unity GLES3 game, translation,
        and truthful GMS/isolated-process boundary detection).

Usage:
    python3 device/run_l1_l4_suite.py --hdc hdc.exe --serial <device-serial> \\
        --label op8t --layers L1,L2,L3,L4 --l3-set op8t_hk_wave2_25 \\
        --l4-preset hk_expanded16 --out ./out/l1-l4
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
PROBES_DIR = REPO_ROOT / "probes"
sys.path.insert(0, str(HERE))
import l4_confidence as l4_conf  # noqa: E402

# Presets for L2 white-box suites:
# - `wire_core`: the exact 7 suites needed to populate 9/9 L1 behavioral contracts + security/provider gates.
# - `full_core`: `wire_core` + `peripheral-contracts` (Camera2, AudioRecord, H.264 encoder, sensors, storage).
L2_PRESETS: dict[str, list[str]] = {
    "wire_core": [
        "wms-contracts",
        "provider-manifest",
        "dialog-before-window",
        "gl-contracts",
        "media-contracts",
        "compat-contracts",
        "security-isolation",
    ],
    "full_core": [
        "wms-contracts",
        "provider-manifest",
        "dialog-before-window",
        "gl-contracts",
        "media-contracts",
        "compat-contracts",
        "security-isolation",
        "peripheral-contracts",
    ],
}


def _to_text(val: str | bytes | None) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


def run_cmd(cmd: list[str], timeout: int = 300) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, errors="replace")
        return r.returncode, _to_text(r.stdout), _to_text(r.stderr)
    except subprocess.TimeoutExpired as exc:
        return 124, _to_text(exc.stdout), f"TIMEOUT after {timeout}s" + (
            ("\n" + _to_text(exc.stderr)) if exc.stderr else ""
        )


def hdc_shell(hdc: str, serial: str, cmd: str, timeout: int = 20) -> str:
    _, out, _ = run_cmd([hdc, "-t", serial, "shell", cmd], timeout=timeout)
    return out


def hdc_send(hdc: str, serial: str, local: Path, remote: str, timeout: int = 45) -> bool:
    real = local.resolve()
    win_path = str(real)
    if os.name != "nt" and hdc.endswith(".exe"):
        rc, out, _ = run_cmd(["wslpath", "-w", str(real)], timeout=10)
        if rc == 0 and out.strip():
            win_path = out.strip()
    rc, _, _ = run_cmd([hdc, "-t", serial, "file", "send", win_path, remote], timeout=timeout)
    return rc == 0


def run_l1(args: argparse.Namespace, out_dir: Path, l2_results_json: Path | None = None) -> dict[str, Any]:
    l1_dir = out_dir / "l1"
    l1_dir.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {}
    label = args.label or "device"

    # 1. probe-device
    pd_cmd = [
        sys.executable, str(PROBES_DIR / "oh_wire_contract.py"),
        "probe-device", "--hdc", args.hdc, "--serial", args.serial,
        "--device-label", label,
        "--out", str(l1_dir / "probe_device.json"),
    ]
    if l2_results_json and l2_results_json.exists():
        pd_cmd += ["--l2-results", str(l2_results_json)]
    rc, out, err = run_cmd(pd_cmd, timeout=60)
    res["probe_device"] = {"rc": rc, "json": str(l1_dir / "probe_device.json"), "summary": out.strip().splitlines()[-1] if out.strip() else err.strip()}

    # 2. probe-behavior
    pb_cmd = [
        sys.executable, str(PROBES_DIR / "oh_wire_contract.py"),
        "probe-behavior", "--hdc", args.hdc, "--serial", args.serial,
        "--device-label", label,
        "--out", str(l1_dir / "probe_behavior.json"),
    ]
    if getattr(args, "l1_sample_package", ""):
        pb_cmd += ["--sample-package", args.l1_sample_package]
    if l2_results_json and l2_results_json.exists():
        pb_cmd += ["--l2-results", str(l2_results_json)]
    rc, out, err = run_cmd(pb_cmd, timeout=120)
    res["probe_behavior"] = {"rc": rc, "json": str(l1_dir / "probe_behavior.json"), "summary": out.strip().splitlines()[-1] if out.strip() else err.strip()}

    # 3. probe-gms-d2
    gms_cmd = [
        sys.executable, str(PROBES_DIR / "oh_wire_contract.py"),
        "probe-gms-d2", "--hdc", args.hdc, "--serial", args.serial,
        "--device-label", label,
        "--out", str(l1_dir / "probe_gms_d2.json"),
    ]
    if args.require_gms_d2:
        gms_cmd.append("--require-gms-d2")
    rc, out, err = run_cmd(gms_cmd, timeout=60)
    res["probe_gms_d2"] = {"rc": rc, "json": str(l1_dir / "probe_gms_d2.json"), "summary": out.strip().splitlines()[-1] if out.strip() else err.strip()}

    # 4. ADR-0012 security_audit
    sec_cmd = [
        sys.executable, str(PROBES_DIR / "security_audit.py"),
        "--hdc", args.hdc, "--serial", args.serial,
        "--device-label", label,
        "--out", str(l1_dir / "security_audit.json"),
    ]
    if args.westlake_source:
        sec_cmd += ["--westlake-source", str(args.westlake_source)]
    rc, out, err = run_cmd(sec_cmd, timeout=90)
    res["security_audit"] = {"rc": rc, "json": str(l1_dir / "security_audit.json"), "summary": out.strip().splitlines()[-1] if out.strip() else err.strip()}

    l2_wired = bool(l2_results_json and l2_results_json.exists())
    host_passed = all(res[k]["rc"] == 0 for k in ("probe_device", "probe_gms_d2", "security_audit"))
    passed = host_passed and (res["probe_behavior"]["rc"] == 0)
    return {
        "passed": passed,
        "host_passed": host_passed,
        "l2_wired": l2_wired,
        "checks": res,
    }


def parse_l2_hilog(text: str, prefix: str) -> dict[str, Any]:
    rows: dict[str, str] = {}
    pat = re.compile(re.escape(prefix) + r"(\S+)\s+(PASS|FAIL|ABSENT|OK|SKIP)\b", re.I)
    for line in text.splitlines():
        m = pat.search(line)
        if m:
            st = m.group(2).upper()
            if st == "OK":
                st = "PASS"
            rows[m.group(1)] = st
    counts = {"PASS": 0, "ABSENT": 0, "FAIL": 0, "SKIP": 0}
    for st in rows.values():
        counts[st] = counts.get(st, 0) + 1
    return {"counts": counts, "rows": rows}


def parse_l2_probe_results(raw: Any) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Parse `probes/run_suite.py` `probe-results.json` into totals + per-suite summaries."""
    totals = {"suites_run": 0, "suites_passed": 0, "contracts_pass": 0, "contracts_absent": 0, "contracts_fail": 0}
    suites: list[dict[str, Any]] = []
    rows = raw.get("results", raw) if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return totals, suites
    by_probe: dict[str, dict[str, Any]] = {}
    for r in rows:
        if not isinstance(r, dict) or "row" in r:
            continue
        pname = str(r.get("probe", "unknown"))
        by_probe[pname] = {
            "name": pname,
            "passed": bool(r.get("passed")),
            "verdict": str(r.get("verdict", "")),
            "has_contracts": False,
            "counts": {"PASS": 0, "ABSENT": 0, "FAIL": 0},
        }
    for r in rows:
        if not isinstance(r, dict) or "row" not in r:
            continue
        pname = str(r.get("probe", "unknown")).split("/", 1)[0]
        outcome = str(r.get("outcome", "")).upper()
        if outcome == "PASS":
            totals["contracts_pass"] += 1
        elif outcome == "ABSENT":
            totals["contracts_absent"] += 1
        elif outcome == "FAIL":
            totals["contracts_fail"] += 1
        parent = by_probe.get(pname)
        if parent and outcome in parent["counts"]:
            parent["has_contracts"] = True
            parent["counts"][outcome] += 1
    for s in by_probe.values():
        totals["suites_run"] += 1
        if s["passed"]:
            totals["suites_passed"] += 1
        suites.append(s)
    return totals, suites


def resolve_l2_selection(l2_only: str, l2_preset: str) -> list[str]:
    if l2_only:
        return [item.strip() for item in l2_only.split(",") if item.strip()]
    if l2_preset and l2_preset in L2_PRESETS:
        return list(L2_PRESETS[l2_preset])
    return []


def is_wms_screen_locked(wms_dump: str) -> bool:
    """Return True iff SCBScreenLock appears in the active visible WMS section above the separator."""
    top_section = (wms_dump or "").split(
        "---------------------------------------------------------------------------------------", 1
    )[0]
    return "SCBScreenLock" in top_section


def keep_screen_awake(hdc: str, serial: str, *, max_unlock_attempts: int = 3) -> bool:
    """Wake display, extend timeout, and verify SCBScreenLock is dismissed with bounded retries."""
    hdc_shell(
        hdc,
        serial,
        "power-shell wakeup >/dev/null 2>&1; power-shell setmode 602 >/dev/null 2>&1; "
        "power-shell timeout -o 86400000 >/dev/null 2>&1",
        timeout=15,
    )
    time.sleep(0.6)
    for attempt in range(max(1, max_unlock_attempts)):
        wms = hdc_shell(hdc, serial, "hidumper -s WindowManagerService -a -a", timeout=12)
        if not is_wms_screen_locked(wms):
            return True
        # Swipe straight up across the center to dismiss OHOS 7.0 SCBScreenLock, then re-verify
        hdc_shell(hdc, serial, "uinput -T -m 540 2000 540 500 200 >/dev/null 2>&1", timeout=12)
        time.sleep(1.0)
    wms_final = hdc_shell(hdc, serial, "hidumper -s WindowManagerService -a -a", timeout=12)
    return not is_wms_screen_locked(wms_final)


def run_l2(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    """Delegate L2 white-box contract verification directly to probes/run_suite.py --mode bms."""
    l2_dir = out_dir / "l2"
    l2_dir.mkdir(parents=True, exist_ok=True)
    keep_screen_awake(args.hdc, args.serial)
    # Return to OHOS desktop before L2 so stale landscape/fullscreen apps from prior runs
    # do not sit directly underneath multi-Activity WMS probes (e.g. wms-contracts).
    hdc_shell(args.hdc, args.serial, "uinput -K -d 1 -u 1 >/dev/null 2>&1 || true", timeout=10)
    time.sleep(1.5)
    results_json = l2_dir / "probe-results.json"
    if results_json.exists():
        results_json.unlink()

    stage_dir = (l2_dir / "stage").resolve()
    cmd = [
        sys.executable, str(PROBES_DIR / "run_suite.py"),
        "--mode", "bms",
        "--hdc", args.hdc,
        "--serial", args.serial,
        "--commit-label", args.label or "bms-live",
        "--staging-dir", str(stage_dir),
        "--work", str((l2_dir / "work").resolve()),
        "--results", str(results_json),
        "--timeout", "90",
    ]
    for item in resolve_l2_selection(args.l2_only, getattr(args, "l2_preset", "")):
        cmd += ["--only", item]

    rc, out, err = run_cmd(cmd, timeout=900)
    (l2_dir / "run_suite.log").write_text(out + ("\nSTDERR:\n" + err if err else ""), encoding="utf-8", errors="replace")

    totals = {"suites_run": 0, "suites_passed": 0, "contracts_pass": 0, "contracts_absent": 0, "contracts_fail": 0}
    suites: list[dict[str, Any]] = []
    if results_json.exists():
        try:
            raw = json.loads(results_json.read_text(encoding="utf-8", errors="replace"))
            totals, suites = parse_l2_probe_results(raw)
            for s in suites:
                if s.get("has_contracts"):
                    c = s["counts"]
                    print(
                        f"  [L2] {s['name']}: pass={c['PASS']} absent={c['ABSENT']} fail={c['FAIL']} ok={s['passed']}",
                        flush=True,
                    )
                else:
                    print(
                        f"  [L2] {s['name']}: verdict={'PASS' if s['passed'] else 'FAIL'} ({s['verdict'][:120]})",
                        flush=True,
                    )
        except Exception as exc:
            print(f"  [L2] failed to parse {results_json}: {exc}", flush=True)

    passed = rc == 0 and totals["suites_run"] > 0 and totals["suites_passed"] == totals["suites_run"] and totals["contracts_fail"] == 0
    return {"passed": passed, "rc": rc, "totals": totals, "suites": suites, "results_json": str(results_json)}


PASS_STATES = {
    "L3": {"PASS_INTERACTIVE", "PASS_EXTERNAL_HANDOFF", "PASS_STABLE_GATE"},
    "L4": {"PASS_FULL_AV", "PASS_FUNCTIONAL"},
}


def run_with_summary(cmd: list[str], path: Path, layer: str) -> tuple[int, dict[str, Any]]:
    """Validate this invocation's complete inventory, never a previous run's file."""
    run_id = uuid.uuid4().hex
    rc = subprocess.run([*cmd, "--run-id", run_id], stdin=subprocess.DEVNULL).returncode
    try:
        summary = json.loads(path.read_text())
        if not isinstance(summary, dict) or summary.get("run_id") != run_id:
            raise ValueError("missing or stale run ID")
        if layer in PASS_STATES:
            items, key = ("apps", "package") if layer == "L3" else ("journeys", "journey")
            rows = summary[items]
            plan = summary["planned"]
            if not plan or [row[key] for row in rows] != plan:
                raise ValueError("incomplete selection")
            if Counter(row["verdict"] for row in rows) != summary["counts"]:
                raise ValueError("inconsistent verdict counts")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"{layer} summary rejected: {exc}", file=sys.stderr)
        return rc or 1, {}
    return rc, summary


def run_l3(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    l3_dir = out_dir / "l3"
    l3_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(HERE / "hk1000_journey.py"),
        "--hdc", args.hdc, "--serial", args.serial,
        "--label", f"{args.label or args.serial}-{args.l3_set}",
        "--matrix", str(HERE / "hk1000_25_matrix.json"),
        "--set", args.l3_set,
        "--out", str(l3_dir),
    ]
    if args.l3_limit > 0:
        cmd += ["--limit", str(args.l3_limit)]
    if args.l3_only:
        cmd += ["--only", args.l3_only]
    summary_path = l3_dir / "summary.json"
    rc, summary = run_with_summary(cmd, summary_path, "L3")
    return {"rc": rc, "set": args.l3_set, "counts": summary.get("counts", {}), "summary_json": str(summary_path)}


def run_l4(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    l4_dir = out_dir / "l4"
    l4_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(HERE / "l4_functional_journeys.py"),
        "--hdc", args.hdc, "--serial", args.serial,
        "--label", args.label or args.serial,
        "--out", str(l4_dir),
    ]
    effective_preset = (
        args.l4_preset if args.l4_preset is not None else ("" if args.l4_only else "hk_expanded16")
    )
    if effective_preset:
        cmd += ["--preset", effective_preset]
    if args.l4_only:
        cmd += ["--only", args.l4_only]
    if getattr(args, "l4_auto_install", False):
        cmd += ["--auto-install"]
    if getattr(args, "l4_cleanup_installed", False):
        cmd += ["--cleanup-installed"]
    summary_path = l4_dir / "summary.json"
    rc, summary = run_with_summary(cmd, summary_path, "L4")
    journeys = [
        {"journey": j["journey"], "package": j["package"], "verdict": j["verdict"], "why": j["why"]}
        for j in summary.get("journeys", [])
    ]
    return {
        "rc": rc,
        "preset": effective_preset,
        "counts": summary.get("counts", {}),
        "failure_buckets": l4_conf.summarize_failure_buckets(journeys),
        "journeys": journeys,
        "summary_json": str(summary_path),
    }


def run_oracle_selftest() -> dict[str, Any]:
    test_script = REPO_ROOT / "tests" / "test_l4_oracles.py"
    if not test_script.exists():
        return {"passed": False, "rc": 1, "summary": "tests/test_l4_oracles.py missing"}
    rc, out, err = run_cmd([sys.executable, str(test_script)], timeout=30)
    last = out.strip().splitlines()[-1] if out.strip() else err.strip()
    return {"passed": rc == 0, "rc": rc, "summary": last}


def run_soak(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    soak_dir = out_dir / "soak"
    soak_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(HERE / "l4_soak_gate.py"),
        "--hdc", args.hdc, "--serial", args.serial,
        "--label", f"{args.label or args.serial}-soak",
        "--cycles", str(args.soak_cycles),
        "--out", str(soak_dir),
    ]
    summary_path = soak_dir / "soak_summary.json"
    rc, summary = run_with_summary(cmd, summary_path, "SOAK")
    return {"rc": rc, "summary": summary, "summary_json": str(summary_path)}


def compute_overall_passed(card: dict[str, Any]) -> bool:
    checks: list[bool] = []
    if "harness_selftest" in card:
        checks.append(bool(card["harness_selftest"].get("passed")))
    if "L1" in card:
        l1 = card["L1"]
        # When L2 was also run (or --l2-results supplied), require full 9/9 behavioral wire gate;
        # when L1 ran standalone without L2, require host liveness + GMS D2 + security audit.
        checks.append(bool(l1.get("passed") if l1.get("l2_wired") else l1.get("host_passed")))
    if "L2" in card:
        checks.append(bool(card["L2"].get("passed")))
    for layer, allowed in PASS_STATES.items():
        if layer in card:
            counts = card[layer].get("counts") or {}
            checks.append(card[layer].get("rc") == 0 and bool(counts) and all(
                key in allowed and type(value) is int and value > 0 for key, value in counts.items()
            ))
    if "SOAK" in card:
        checks.append(card["SOAK"].get("rc") == 0 and
                      (card["SOAK"].get("summary") or {}).get("gate_passed") is True)
    return bool(checks) and all(checks)


def compute_suite_cake_confidence(card: dict[str, Any]) -> dict[str, Any]:
    """Compute per-layer L1-L4 Cake Confidence telemetry strictly over executed layers."""
    executed: dict[str, float] = {}
    layer_status: dict[str, str] = {}

    if "L1" in card:
        l1_s = l4_conf.score_l1_layer(card.get("L1"))
        executed["L1"] = float(l1_s.get("score", 0.0))
        layer_status["L1"] = f"{executed['L1'] * 100.0:.1f}%"
        l1_base_ok = bool(l1_s.get("passed", False))
    else:
        layer_status["L1"] = "not_run"
        l1_base_ok = True

    if "L2" in card:
        l2_s = l4_conf.score_l2_layer(card.get("L2"))
        executed["L2"] = float(l2_s.get("score", 0.0))
        layer_status["L2"] = f"{executed['L2'] * 100.0:.1f}%"
        l2_zero_fail = int(l2_s.get("contracts_fail", 0)) == 0 and bool(l2_s.get("passed", False))
    else:
        layer_status["L2"] = "not_run"
        l2_zero_fail = True

    coverage = {}
    for layer, allowed in PASS_STATES.items():
        if layer not in card:
            layer_status[layer] = "not_run"
            continue
        counts = card[layer].get("counts") or {}
        total = sum(counts.values())
        passed = sum(n for state, n in counts.items() if state in allowed)
        coverage[layer] = {"passed": passed, "total": total}
        executed[layer] = passed / total if total and card[layer].get("rc") == 0 else 0.0
        layer_status[layer] = f"{executed[layer] * 100:.1f}%"

    total_w = sum(l4_conf.CAKE_WEIGHTS[k] for k in executed)
    base_gate_ok = bool(l1_base_ok and l2_zero_fail)
    if total_w > 0.0:
        raw_weighted = sum(l4_conf.CAKE_WEIGHTS[k] * executed[k] for k in executed) / total_w
    else:
        raw_weighted = 0.0
    capped = raw_weighted if base_gate_ok else min(raw_weighted, 0.50)
    cake_pct = round(capped * 100.0, 2)
    meets_target = bool(
        executed
        and base_gate_ok
        and compute_overall_passed(card)
        and all(v >= 0.95 for v in executed.values())
        and cake_pct >= 95.0
    )
    return {
        "cake_confidence_pct": cake_pct,
        "meets_target": meets_target,
        "target_pct": 95.0,
        "base_gate_ok": base_gate_ok,
        "executed_layers": sorted(executed.keys()),
        "layer_status": layer_status,
        "coverage": coverage,
        "l4_confusion": None,  # Independent labels are only available to audit_harness_confidence.
    }


def render_markdown(card: dict[str, Any]) -> str:
    lines = [
        f"# Westlake v2 Unified L1–L4 Verification Report ({card['label']})",
        "",
        f"- **Timestamp (UTC):** {card['timestamp_utc']}",
        f"- **Layers Executed:** {', '.join(card['layers'])}",
        f"- **Overall Gate:** `{'PASS' if card.get('overall_passed') else 'FAIL'}`",
        f"- **Elapsed:** {card['elapsed_s']} s",
        "",
    ]
    if "harness_selftest" in card:
        hs = card["harness_selftest"]
        lines.append(f"- **Pre-Flight Adversarial Oracle Self-Test:** `{'PASS' if hs['passed'] else 'FAIL'}` (`{hs['summary']}`)")
        lines.append("")
    if "cake_confidence" in card:
        ck = card["cake_confidence"]
        ls = ck.get("layer_status") or {}
        lines.append("## L1–L4 Cake Confidence Summary")
        lines.append(
            f"- **Composite Cake Confidence (Executed Layers={','.join(ck.get('executed_layers') or [])}):** "
            f"`{ck.get('cake_confidence_pct', 0.0):.2f}%` "
            f"(target `>={ck.get('target_pct', 95.0):.1f}%`, base_gate_ok=`{ck.get('base_gate_ok')}`, "
            f"meets_target=`{ck.get('meets_target')}`)"
        )
        lines.append(
            f"- **Layer Scores:** L1=`{ls.get('L1', 'not_run')}` (w=0.15) | "
            f"L2=`{ls.get('L2', 'not_run')}` (w=0.15) | "
            f"L3=`{ls.get('L3', 'not_run')}` (w=0.25) | "
            f"L4=`{ls.get('L4', 'not_run')}` (w=0.45)"
        )
        lines.append("")
    if "L1" in card:
        l1 = card["L1"]
        l1_note = "L2-wired" if l1.get("l2_wired") else "host-only; pass L2 or --l2-results for 9/9 behavioral gate"
        lines.append(f"## L1 — Host, Wire Contract, GMS D2 & Security Audit (`{l1_note}`)")
        for k, v in l1["checks"].items():
            lines.append(f"- **{k}** (rc={v['rc']}): `{v['summary']}`")
        lines.append("")
    if "L2" in card:
        t = card["L2"]["totals"]
        lines.append(f"## L2 — Framework & Subsystem Contracts ({t['suites_passed']}/{t['suites_run']} suites, pass={t['contracts_pass']} absent={t['contracts_absent']} fail={t['contracts_fail']})")
        for s in card["L2"]["suites"]:
            if s.get("has_contracts"):
                c = s["counts"]
                lines.append(f"- **{s['name']}**: PASS={c['PASS']} ABSENT={c['ABSENT']} FAIL={c['FAIL']}")
            else:
                st = "PASS" if s.get("passed") else "FAIL"
                lines.append(f"- **{s['name']}**: **{st}** (`{s.get('verdict', '')[:160]}`)")
        lines.append("")
    if "L3" in card:
        lines.append(f"## L3 — HK1000 Batch Stability Gate (`{card['L3']['set']}`)")
        lines.append(f"- Verdict counts: `{json.dumps(card['L3']['counts'])}`")
        lines.append("")
    if "L4" in card:
        lines.append(f"## L4 — Deep Functional End-to-End Journeys (`{card['L4'].get('preset') or 'custom'}`)")
        lines.append(f"- Verdict counts: `{json.dumps(card['L4']['counts'])}`")
        fb = card["L4"].get("failure_buckets") or {}
        if fb:
            lines.append(
                f"- Failure taxonomy (strict; `APP_WORKING_UI_SCRIPT_BLOCKED` never counts as PASS): "
                f"`PASS={fb.get('pass_count', 0)}`, "
                f"`PLATFORM_DEFECT={fb.get('platform_defect_count', 0)}`, "
                f"`APP_WORKING_UI_SCRIPT_BLOCKED={fb.get('ui_script_blocked_count', 0)}`, "
                f"`EXTERNAL_GATE={fb.get('external_gate_count', 0)}`"
            )
        lines.append("")
        lines.append("| Journey | Package | Verdict | Evidence |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for j in card["L4"].get("journeys", []):
            lines.append(f"| `{j['journey']}` | `{j['package']}` | **{j['verdict']}** | {j['why']} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Unified Westlake v2 L1->L2->L3->L4 validation runner")
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--layers", default="L1,L4", help="Comma-separated subset of L1,L2,L3,L4,SOAK")
    ap.add_argument("--require-gms-d2", action="store_true")
    ap.add_argument("--westlake-source", default="")
    ap.add_argument("--l1-sample-package", default="", help="Override bundle used by L1 probe-behavior timing check")
    ap.add_argument("--l2-results", type=Path, default=None, help="Existing L2 probe-results.json to wire into standalone L1")
    ap.add_argument("--l2-preset", choices=("", "wire_core", "full_core"), default="", help="Curated L2 suite subset")
    ap.add_argument("--l2-only", default="")
    ap.add_argument("--l3-set", default="op8t_hk_wave2_25")
    ap.add_argument("--l3-only", default="")
    ap.add_argument("--l3-limit", type=int, default=0)
    ap.add_argument("--l4-preset", default=None)
    ap.add_argument("--l4-only", default="")
    ap.add_argument("--l4-auto-install", action="store_true", help="Pass --auto-install to L4 runner (avoids pre-L2 bm install races)")
    ap.add_argument("--l4-cleanup-installed", action="store_true", help="Pass --cleanup-installed to L4 runner")
    ap.add_argument("--soak-cycles", type=int, default=3)
    ap.add_argument("--strict-exit", action="store_true", help="Exit 1 when overall_passed is False")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    layers = [s.strip().upper() for s in args.layers.split(",") if s.strip()]
    if not layers or set(layers) - {"L1", "L2", "L3", "L4", "SOAK"}:
        ap.error("expected one or more of L1,L2,L3,L4,SOAK")
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    card: dict[str, Any] = {
        "label": args.label or args.serial,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "layers": layers,
    }

    if "L4" in layers or "SOAK" in layers:
        print("=== [Pre-Flight] Adversarial L4 Oracle Self-Test ===", flush=True)
        card["harness_selftest"] = run_oracle_selftest()
        print(f"  -> {card['harness_selftest']['summary']}", flush=True)
        if not card["harness_selftest"]["passed"]:
            print("ABORT: L4 oracle self-test failed!", file=sys.stderr)
            return 2

    l2_results_path: Path | None = args.l2_results if (args.l2_results and args.l2_results.exists()) else None
    needs_display = any(layer in layers for layer in ("L2", "L3", "L4", "SOAK"))
    try:
        if "L2" in layers:
            print("=== [L2] Framework & Subsystem Contract Suites ===", flush=True)
            card["L2"] = run_l2(args, args.out)
            cand = args.out / "l2" / "probe-results.json"
            if cand.exists():
                l2_results_path = cand
        if "L1" in layers:
            print("=== [L1] Host, Wire Contract, GMS D2 & Security Audit ===", flush=True)
            card["L1"] = run_l1(args, args.out, l2_results_json=l2_results_path)
        if "L3" in layers:
            keep_screen_awake(args.hdc, args.serial)
            print(f"=== [L3] HK1000 Batch Stability Gate ({args.l3_set}) ===", flush=True)
            card["L3"] = run_l3(args, args.out)
        if "L4" in layers:
            keep_screen_awake(args.hdc, args.serial)
            print(f"=== [L4] Deep Functional Journeys ({args.l4_preset or args.l4_only}) ===", flush=True)
            card["L4"] = run_l4(args, args.out)
        if "SOAK" in layers:
            keep_screen_awake(args.hdc, args.serial)
            print(f"=== [SOAK] Multi-App Endurance & Leak Gate (cycles={args.soak_cycles}) ===", flush=True)
            card["SOAK"] = run_soak(args, args.out)
    finally:
        if needs_display:
            hdc_shell(args.hdc, args.serial, "power-shell timeout -r >/dev/null 2>&1", timeout=10)

    card["overall_passed"] = compute_overall_passed(card)
    card["cake_confidence"] = compute_suite_cake_confidence(card)
    card["elapsed_s"] = round(time.monotonic() - t0, 1)
    (args.out / "l1_l4_scorecard.json").write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n")
    (args.out / "L1_L4_REPORT.md").write_text(render_markdown(card), encoding="utf-8")
    print(f"\nALL DONE ({card['elapsed_s']}s, overall_passed={card['overall_passed']}): {args.out / 'L1_L4_REPORT.md'}", flush=True)
    if args.strict_exit and not card["overall_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
