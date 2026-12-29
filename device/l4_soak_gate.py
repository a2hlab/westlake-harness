#!/usr/bin/env python3
"""l4_soak_gate.py -- Multi-app endurance, RSS memory, FD leak, and zygote stability gate.

Cycles repeatedly through a diverse workload of real heavy Android apps on Westlake v2
(OH 7.0 + AOSP 17) to verify long-running stability beyond single-shot L4 journeys:
  - Cold/warm launch & foreground survival across multiple full cycles
  - Live interaction (scroll + visual non-blank + window-clip check) per cycle
  - Per-cycle `zygote` VmRSS, `zygote` open FD count, app VmRSS, and PID tracking
  - Faultlog delta audit (`cppcrash` / `jscrash` / `appfreeze` / `sysfreeze` == 0)
  - Hard fail-closed bounds on zygote RSS growth and FD growth across cycles

Usage:
    python3 device/l4_soak_gate.py --hdc hdc.exe --serial <device-serial> \\
        --label op8t-r4m-soak --cycles 3 --out ./out/soak
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hk1000_journey as hk  # noqa: E402
import l4_oracles as oracles  # noqa: E402

DEFAULT_WORKLOAD = [
    ("com.zhiliaoapp.musically", "TikTok"),
    ("com.facebook.katana", "Facebook"),
    ("org.videolan.vlc", "VLC"),
    ("com.kiloo.subwaysurf", "SubwaySurfers"),
    ("com.duckduckgo.mobile.android", "DuckDuckGo"),
    ("com.cnn.mobile.android.phone", "CNN"),
]


def _proc_stats(dev: hk.OhDevice, pid: int | None) -> dict[str, int | None]:
    unknown = {"rss_kb": None, "fds": None}
    if not pid:
        return unknown
    out = dev.shell(
        f"grep -E '^VmRSS:' /proc/{pid}/status && "
        f'entries=$(ls -1 /proc/{pid}/fd) && [ -n "$entries" ] && echo FD_COUNT=$(echo "$entries" | wc -l)',
        timeout=8,
    )
    rss = re.search(r"(?m)^VmRSS:\s*(\d+)", out)
    fds = re.search(r"(?m)^FD_COUNT=\s*(\d+)", out)
    if not rss or not fds or int(rss[1]) == 0 or int(fds[1]) == 0:
        return unknown
    return {"rss_kb": int(rss[1]), "fds": int(fds[1])}


def _mb(value: int | None) -> str:
    return "unknown" if value is None else str(value // 1024)


def _zygote_pid(dev: hk.OhDevice) -> int | None:
    out = dev.shell("pidof zygote 2>/dev/null || ps -ef | grep ' zygote$' | grep -v grep", timeout=8)
    m = re.search(r"\b(\d+)\b", out)
    return int(m.group(1)) if m else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    ap.add_argument("--label", default="soak")
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--apps", default="", help="Optional comma-separated package names")
    ap.add_argument("--max-zygote-rss-growth-mb", type=float, default=64.0)
    ap.add_argument("--max-zygote-fd-growth", type=int, default=32)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    dev = hk.OhDevice(args.hdc, args.serial)
    marker = f"/data/local/tmp/l4_soak_marker_{uuid.uuid4().hex}"
    marked = dev.shell(f"touch {marker} && echo CREATED", timeout=8).strip() == "CREATED"

    if args.apps:
        workload = [(p.strip(), p.strip()) for p in args.apps.split(",") if p.strip()]
    else:
        installed = dev.shell("bm dump -a", timeout=15)
        workload = [(pkg, name) for pkg, name in DEFAULT_WORKLOAD if pkg in installed]

    zpid0 = _zygote_pid(dev)
    z0 = _proc_stats(dev, zpid0)
    print(f"SOAK START label={args.label} cycles={args.cycles} apps={len(workload)} zygote_pid={zpid0} z0={z0}", flush=True)

    records: list[dict[str, Any]] = []
    zygote_samples: list[dict[str, Any]] = [{"cycle": 0, "pid": zpid0, **z0}]
    t0 = time.monotonic()

    for cycle in range(1, args.cycles + 1):
        print(f"\n=== Cycle {cycle}/{args.cycles} ===", flush=True)
        for pkg, name in workload:
            ability = dev.resolve_main_ability(pkg)
            if not ability:
                records.append({"cycle": cycle, "package": pkg, "name": name, "ok": False, "why": "no_ability"})
                continue
            dev.home()
            time.sleep(0.5)
            dev.shell(f"aa force-stop {pkg} 2>/dev/null", timeout=10)
            time.sleep(0.5)
            ts = time.monotonic()
            dev.shell(f"aa start -a {ability} -b {pkg}", timeout=15)
            time.sleep(6.0)
            pid = dev.pid_of(pkg)
            fg_pkg, _ = dev.foreground_info()
            shot = args.out / f"c{cycle}_{pkg}.jpeg"
            dev.screenshot(shot)
            std = hk.image_stddev(shot) or 0.0
            if std < 8.0:
                time.sleep(4.0)
                dev.screenshot(shot)
                std = hk.image_stddev(shot) or 0.0
                fg_pkg, _ = dev.foreground_info()
                pid = pid or dev.pid_of(pkg)
            clip = oracles.detect_window_clip(shot)
            # Perform one scroll interaction and confirm app stays alive in foreground
            dev.scroll_up()
            time.sleep(1.2)
            pid_after = dev.pid_of(pkg)
            fg_after, _ = dev.foreground_info()
            app_mem = _proc_stats(dev, pid_after)
            ok = (
                pid is not None
                and pid_after == pid
                and fg_pkg == pkg
                and fg_after == pkg
                and app_mem["rss_kb"] is not None and app_mem["fds"] is not None
                and std >= 8.0
                and not clip.get("clipped")
            )
            rec = {
                "cycle": cycle,
                "package": pkg,
                "name": name,
                "elapsed_s": round(time.monotonic() - ts, 1),
                "pid": pid,
                "same_pid": pid_after == pid,
                "fg_pkg": fg_pkg,
                "fg_after": fg_after,
                "std": std,
                "clipped": bool(clip.get("clipped")),
                "app_rss_kb": app_mem["rss_kb"],
                "app_fds": app_mem["fds"],
                "ok": ok,
            }
            records.append(rec)
            print(
                f"  [c{cycle}] {name} ({pkg}): ok={ok} pid={pid} fg={fg_after} "
                f"std={std:.1f} clip={rec['clipped']} rss={_mb(app_mem['rss_kb'])}MB fds={app_mem['fds']}",
                flush=True,
            )
            dev.shell(f"aa force-stop {pkg} 2>/dev/null", timeout=10)

        zpid_now = _zygote_pid(dev)
        z_now = _proc_stats(dev, zpid_now)
        zygote_samples.append({"cycle": cycle, "pid": zpid_now, **z_now})
        print(f"  [c{cycle}] zygote pid={zpid_now} rss={_mb(z_now['rss_kb'])}MB fds={z_now['fds']}", flush=True)

    fault_raw = dev.shell(
        f"find /data/log/faultlog/faultlogger/ -newer {marker} -type f 2>/dev/null && echo SCAN_FINISHED",
        timeout=10,
    )
    faults = [
        line.strip()
        for line in fault_raw.splitlines()
        if line.strip() and any(k in line.lower() for k in ("cppcrash", "jscrash", "appfreeze", "sysfreeze"))
    ]
    dev.shell(f"rm -f {marker}", timeout=8)
    z_end = zygote_samples[-1]
    z_same_pid = zpid0 is not None and z_end["pid"] == zpid0
    samples_ok = all(x["pid"] == zpid0 and x["rss_kb"] is not None and x["fds"] is not None
                     for x in zygote_samples)
    scan_ok = marked and fault_raw.strip().splitlines()[-1:] == ["SCAN_FINISHED"]
    rss_growth_mb = round((z_end["rss_kb"] - z0["rss_kb"]) / 1024.0, 2) if samples_ok else None
    fd_growth = z_end["fds"] - z0["fds"] if samples_ok else None
    pass_count = sum(1 for r in records if r["ok"])
    total_runs = len(records)
    gate_ok = (
        z_same_pid and samples_ok and scan_ok
        and len(faults) == 0
        and rss_growth_mb <= args.max_zygote_rss_growth_mb
        and fd_growth <= args.max_zygote_fd_growth
        and pass_count == total_runs
        and total_runs > 0
    )

    summary = {
        "run_id": args.run_id,
        "label": args.label,
        "elapsed_s": round(time.monotonic() - t0, 1),
        "cycles": args.cycles,
        "total_runs": total_runs,
        "pass_runs": pass_count,
        "zygote_same_pid": z_same_pid,
        "zygote_rss_growth_mb": rss_growth_mb,
        "zygote_fd_growth": fd_growth,
        "zygote_samples": zygote_samples,
        "faults": faults,
        "fault_scan_complete": scan_ok,
        "samples_complete": samples_ok,
        "gate_passed": gate_ok,
        "runs": records,
    }
    (args.out / "soak_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(
        f"\nSOAK DONE ({summary['elapsed_s']}s): {pass_count}/{total_runs} ok | "
        f"zygote_same_pid={z_same_pid} rss_growth={rss_growth_mb}MB fd_growth={fd_growth} "
        f"faults={len(faults)} gate_passed={gate_ok}",
        flush=True,
    )
    return 0 if gate_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
