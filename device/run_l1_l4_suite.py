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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
PROBES_DIR = REPO_ROOT / "probes"

# Standard L2 white-box contract probe APKs built in westlake-harness/probes/
L2_PROBES: list[dict[str, Any]] = [
    {"name": "wms-contracts", "apk": "wms-contracts/out/wms-contracts-probe.apk",
     "pkg": "org.westlake.probe.wms", "ability": "org.westlake.probe.wms.MainActivity",
     "prefix": "WMS_CONTRACT ", "done": "WMS_CONTRACTS_DONE", "wait_s": 12},
    {"name": "framework-contracts", "apk": "framework-contracts/out/framework-contracts-probe.apk",
     "pkg": "org.westlake.probe.framework", "ability": "org.westlake.probe.framework.MainActivity",
     "prefix": "FW_CONTRACT ", "done": "FW_CONTRACTS_DONE", "wait_s": 14},
    {"name": "compat-contracts", "apk": "compat-contracts/out/compat-contracts-probe.apk",
     "pkg": "org.westlake.probe.compat", "ability": "org.westlake.probe.compat.MainActivity",
     "prefix": "COMPAT_CONTRACT ", "done": "COMPAT_CONTRACTS_DONE", "wait_s": 10},
    {"name": "gl-contracts", "apk": "gl-contracts/out/gl-contracts-probe.apk",
     "pkg": "org.westlake.probe.gl", "ability": "org.westlake.probe.gl.MainActivity",
     "prefix": "GL_CONTRACT ", "done": "GL_CONTRACTS_DONE", "wait_s": 14},
    {"name": "media-contracts", "apk": "media-contracts/out/media-contracts-probe.apk",
     "pkg": "org.westlake.probe.media", "ability": "org.westlake.probe.media.MainActivity",
     "prefix": "MEDIA_CONTRACT ", "done": "MEDIA_CONTRACTS_DONE", "wait_s": 14},
    {"name": "icu-data", "apk": "icu-data/out/icu-data-probe.apk",
     "pkg": "org.westlake.probe.icu", "ability": "org.westlake.probe.icu.MainActivity",
     "prefix": "ICU_CONTRACT ", "done": "ICU_DATA_DONE", "wait_s": 8},
    {"name": "libcore-conformance", "apk": "libcore-conformance/out/libcore-conformance-probe.apk",
     "pkg": "org.westlake.probe.libcore", "ability": "org.westlake.probe.libcore.MainActivity",
     "prefix": "LIBCORE_CONTRACT ", "done": "LIBCORE_DONE", "wait_s": 10},
    {"name": "bionic-conformance", "apk": "bionic-conformance/out/bionic-conformance-probe.apk",
     "pkg": "org.westlake.probe.bionic", "ability": "org.westlake.probe.bionic.MainActivity",
     "prefix": "BIONIC_CONTRACT ", "done": "BIONIC_DONE", "wait_s": 10},
    {"name": "security-isolation", "apk": "security-isolation/out/security-isolation-probe.apk",
     "pkg": "org.westlake.probe.security", "ability": "org.westlake.probe.security.MainActivity",
     "prefix": "SEC_CONTRACT ", "done": "SEC_ISOLATION_DONE", "wait_s": 10},
    {"name": "api37-contracts", "apk": "api37-contracts/out/api37-contracts-probe.apk",
     "pkg": "org.westlake.probe.api37", "ability": "org.westlake.probe.api37.MainActivity",
     "prefix": "API37_CONTRACT ", "done": "API37_DONE", "wait_s": 10},
    {"name": "dialog-before-window", "apk": "dialog-before-window/out/dialog-before-window-probe.apk",
     "pkg": "org.westlake.probe.dialog", "ability": "org.westlake.probe.dialog.MainActivity",
     "prefix": "DIALOG_CONTRACT ", "done": "DIALOG_DONE", "wait_s": 8},
    {"name": "peripheral-contracts", "apk": "peripheral-contracts/out/peripheral-contracts-probe.apk",
     "pkg": "org.westlake.probe.peripheral", "ability": "org.westlake.probe.peripheral.MainActivity",
     "prefix": "PERIPH_CONTRACT ", "done": "PERIPH_CONTRACTS_DONE", "wait_s": 10},
]


def run_cmd(cmd: list[str], timeout: int = 300) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, errors="replace")
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or ""), f"TIMEOUT after {timeout}s"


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

    passed = all(v["rc"] == 0 for v in res.values())
    return {"passed": passed, "checks": res}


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


def run_l2(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    """Delegate L2 white-box contract verification directly to probes/run_suite.py --mode bms."""
    l2_dir = out_dir / "l2"
    l2_dir.mkdir(parents=True, exist_ok=True)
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
    if args.l2_only:
        for item in args.l2_only.split(","):
            if item.strip():
                cmd += ["--only", item.strip()]

    rc, out, err = run_cmd(cmd, timeout=900)
    (l2_dir / "run_suite.log").write_text(out + ("\nSTDERR:\n" + err if err else ""), encoding="utf-8", errors="replace")

    totals = {"suites_run": 0, "suites_passed": 0, "contracts_pass": 0, "contracts_absent": 0, "contracts_fail": 0}
    suites: list[dict[str, Any]] = []
    if results_json.exists():
        try:
            raw = json.loads(results_json.read_text(encoding="utf-8", errors="replace"))
            rows = raw.get("results", raw) if isinstance(raw, dict) else raw
            by_probe: dict[str, dict[str, Any]] = {}
            for r in rows:
                if not isinstance(r, dict):
                    continue
                if "row" not in r:
                    pname = r.get("probe", "unknown")
                    by_probe[pname] = {
                        "name": pname,
                        "passed": bool(r.get("passed")),
                        "verdict": r.get("verdict", ""),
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
                    parent["counts"][outcome] += 1
            for s in by_probe.values():
                totals["suites_run"] += 1
                if s["passed"]:
                    totals["suites_passed"] += 1
                suites.append(s)
                c = s["counts"]
                print(
                    f"  [L2] {s['name']}: pass={c['PASS']} absent={c['ABSENT']} fail={c['FAIL']} ok={s['passed']}",
                    flush=True,
                )
        except Exception as exc:
            print(f"  [L2] failed to parse {results_json}: {exc}", flush=True)

    passed = rc == 0 and totals["suites_run"] > 0 and totals["suites_passed"] == totals["suites_run"] and totals["contracts_fail"] == 0
    return {"passed": passed, "rc": rc, "totals": totals, "suites": suites, "results_json": str(results_json)}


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
    rc = subprocess.run(cmd, stdin=subprocess.DEVNULL).returncode
    summary_path = l3_dir / "summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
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
    if args.l4_preset:
        cmd += ["--preset", args.l4_preset]
    if args.l4_only:
        cmd += ["--only", args.l4_only]
    rc = subprocess.run(cmd, stdin=subprocess.DEVNULL).returncode
    summary_path = l4_dir / "summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    return {
        "rc": rc,
        "preset": args.l4_preset,
        "counts": summary.get("counts", {}),
        "journeys": [
            {"journey": j["journey"], "package": j["package"], "verdict": j["verdict"], "why": j["why"]}
            for j in summary.get("journeys", [])
        ],
        "summary_json": str(summary_path),
    }


def render_markdown(card: dict[str, Any]) -> str:
    lines = [
        f"# Westlake v2 Unified L1–L4 Verification Report ({card['label']})",
        "",
        f"- **Timestamp (UTC):** {card['timestamp_utc']}",
        f"- **Layers Executed:** {', '.join(card['layers'])}",
        f"- **Elapsed:** {card['elapsed_s']} s",
        "",
    ]
    if "L1" in card:
        lines.append("## L1 — Host, Wire Contract, GMS D2 & Security Audit")
        for k, v in card["L1"]["checks"].items():
            lines.append(f"- **{k}** (rc={v['rc']}): `{v['summary']}`")
        lines.append("")
    if "L2" in card:
        t = card["L2"]["totals"]
        lines.append(f"## L2 — Framework & Subsystem Contracts ({t['suites_passed']}/{t['suites_run']} suites, pass={t['contracts_pass']} absent={t['contracts_absent']} fail={t['contracts_fail']})")
        for s in card["L2"]["suites"]:
            if "counts" in s:
                c = s["counts"]
                lines.append(f"- **{s['name']}**: PASS={c['PASS']} ABSENT={c['ABSENT']} FAIL={c['FAIL']}")
        lines.append("")
    if "L3" in card:
        lines.append(f"## L3 — HK1000 Batch Stability Gate (`{card['L3']['set']}`)")
        lines.append(f"- Verdict counts: `{json.dumps(card['L3']['counts'])}`")
        lines.append("")
    if "L4" in card:
        lines.append(f"## L4 — Deep Functional End-to-End Journeys (`{card['L4'].get('preset') or 'custom'}`)")
        lines.append(f"- Verdict counts: `{json.dumps(card['L4']['counts'])}`")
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
    ap.add_argument("--layers", default="L1,L4", help="Comma-separated subset of L1,L2,L3,L4")
    ap.add_argument("--require-gms-d2", action="store_true")
    ap.add_argument("--westlake-source", default="")
    ap.add_argument("--l2-only", default="")
    ap.add_argument("--l3-set", default="op8t_hk_wave2_25")
    ap.add_argument("--l3-only", default="")
    ap.add_argument("--l3-limit", type=int, default=0)
    ap.add_argument("--l4-preset", default="hk_expanded16")
    ap.add_argument("--l4-only", default="")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    layers = [s.strip().upper() for s in args.layers.split(",") if s.strip()]
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    card: dict[str, Any] = {
        "label": args.label or args.serial,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "layers": layers,
    }

    l2_results_path: Path | None = None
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
        print(f"=== [L3] HK1000 Batch Stability Gate ({args.l3_set}) ===", flush=True)
        card["L3"] = run_l3(args, args.out)
    if "L4" in layers:
        print(f"=== [L4] Deep Functional Journeys ({args.l4_preset or args.l4_only}) ===", flush=True)
        card["L4"] = run_l4(args, args.out)

    card["elapsed_s"] = round(time.monotonic() - t0, 1)
    (args.out / "l1_l4_scorecard.json").write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n")
    (args.out / "L1_L4_REPORT.md").write_text(render_markdown(card), encoding="utf-8")
    print(f"\nALL DONE ({card['elapsed_s']}s): {args.out / 'L1_L4_REPORT.md'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
