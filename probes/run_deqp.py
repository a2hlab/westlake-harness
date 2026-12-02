#!/usr/bin/env python3
"""Khronos dEQP GLES/EGL/Vulkan APK Conformance Runner & QPA Parser (ADR-0010 Layer 2.1).

Drives an unmodified Khronos dEQP APK (``com.drawelements.deqp``) over ``hdc`` (OpenHarmony /
Westlake) or ``adb`` (stock Android oracle), parses the resulting ``TestResults.qpa`` log,
evaluates pass/fail/not-supported/crash counts against an optional allowlist/baseline, and
writes a structured JSON conformance report.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BEGIN_CASE_RE = re.compile(r"^#beginTestCaseResult\s+(\S+)")
STATUS_RE = re.compile(r'<Result\s+StatusCode="([^"]+)"[^>]*>([^<]*)</Result>')

PASS_STATUSES = frozenset({"Pass", "CompatibilityWarning", "QualityWarning"})
SKIP_STATUSES = frozenset({"NotSupported"})
FAIL_STATUSES = frozenset({"Fail", "ResourceError", "Crash", "Timeout", "InternalError"})


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_qpa(text: str) -> dict[str, Any]:
    """Parse a Khronos dEQP ``.qpa`` result stream into per-case verdicts and summary counts."""
    cases: dict[str, dict[str, str]] = {}
    current_case: str | None = None
    current_status: str | None = None
    current_detail: str = ""

    def flush() -> None:
        nonlocal current_case, current_status, current_detail
        if current_case is not None:
            status = current_status or "Crash"
            cases[current_case] = {"status": status, "detail": current_detail.strip()}
        current_case = None
        current_status = None
        current_detail = ""

    for line in text.splitlines():
        m = BEGIN_CASE_RE.match(line)
        if m:
            flush()
            current_case = m.group(1)
            continue
        if line.startswith("#endTestCaseResult"):
            flush()
            continue
        if line.startswith("#terminateTestCaseResult"):
            parts = line.split(None, 1)
            current_status = parts[1].strip() if len(parts) > 1 else "Crash"
            flush()
            continue
        if current_case is not None:
            sm = STATUS_RE.search(line)
            if sm:
                current_status = sm.group(1)
                current_detail = sm.group(2)
    flush()

    counts = Counter(v["status"] for v in cases.values())
    passed = sum(counts[s] for s in PASS_STATUSES)
    not_supported = sum(counts[s] for s in SKIP_STATUSES)
    failed_cases = sorted(name for name, v in cases.items() if v["status"] not in PASS_STATUSES | SKIP_STATUSES)
    return {
        "total": len(cases),
        "passed": passed,
        "not_supported": not_supported,
        "failed": len(failed_cases),
        "status_counts": dict(sorted(counts.items())),
        "failed_cases": failed_cases,
        "cases": cases,
    }


def evaluate_against_baseline(
    parsed: dict[str, Any],
    allowlist: set[str] | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate parsed dEQP results against an allowlist and/or stock Android baseline."""
    allowed = allowlist or set()
    base_cases = (baseline or {}).get("cases") or {}
    unexpected_failures: list[dict[str, str]] = []
    allowed_failures: list[str] = []
    regressions_vs_baseline: list[str] = []

    for name in parsed["failed_cases"]:
        status = parsed["cases"][name]["status"]
        if name in allowed:
            allowed_failures.append(name)
            continue
        base_status = (base_cases.get(name) or {}).get("status")
        if base_status in PASS_STATUSES:
            regressions_vs_baseline.append(name)
        unexpected_failures.append({"case": name, "status": status, "baseline_status": base_status or "unknown"})

    return {
        "generated_at": utc_now(),
        "total": parsed["total"],
        "passed": parsed["passed"],
        "not_supported": parsed["not_supported"],
        "failed": parsed["failed"],
        "status_counts": parsed["status_counts"],
        "allowed_failure_count": len(allowed_failures),
        "unexpected_failure_count": len(unexpected_failures),
        "regressions_vs_baseline_count": len(regressions_vs_baseline),
        "gate_passed": len(unexpected_failures) == 0 and parsed["total"] > 0,
        "unexpected_failures": unexpected_failures[:100],
        "regressions_vs_baseline": regressions_vs_baseline[:100],
    }


def run_deqp_on_oh(
    hdc: str,
    serial: str,
    case_filter: str,
    out_qpa: Path,
    timeout_s: int = 300,
) -> tuple[bool, str]:
    """Launch ``com.drawelements.deqp`` on OH with a case filter and pull ``TestResults.qpa``."""
    base = shlex.split(hdc) + ["-t", serial]
    remote_qpa = "/data/local/tmp/deqp_results.qpa"
    cmd_line = f"--deqp-case={case_filter} --deqp-log-filename={remote_qpa}"
    subprocess.run(
        base + ["shell", f"aa force-stop com.drawelements.deqp >/dev/null 2>&1; rm -f {remote_qpa}"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    launch = subprocess.run(
        base + [
            "shell",
            "aa start -b com.drawelements.deqp -a android.app.NativeActivity "
            f"--ps cmdLine {shlex.quote(cmd_line)}",
        ],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if launch.returncode != 0:
        return False, f"aa start failed: {(launch.stdout + launch.stderr).strip()[:200]}"

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(3.0)
        chk = subprocess.run(
            base + ["shell", f"grep -q '#endSession' {remote_qpa} 2>/dev/null && echo DONE || pidof com.drawelements.deqp"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        text = chk.stdout.strip()
        if "DONE" in text or not text:
            break

    out_qpa.parent.mkdir(parents=True, exist_ok=True)
    out_qpa.unlink(missing_ok=True)
    recv = subprocess.run(
        base + ["file", "recv", remote_qpa, out_qpa.name],
        cwd=str(out_qpa.parent),
        capture_output=True, text=True, timeout=60, check=False,
    )
    if recv.returncode != 0 or not out_qpa.exists():
        return False, f"failed to pull {remote_qpa}"
    return True, "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse", help="Parse an existing TestResults.qpa and evaluate gates")
    p_parse.add_argument("--qpa", type=Path, required=True)
    p_parse.add_argument("--allowlist", type=Path, help="Optional newline-separated allowed-failure case names")
    p_parse.add_argument("--baseline", type=Path, help="Optional baseline parsed JSON (e.g. stock Android oracle)")
    p_parse.add_argument("--out", type=Path, help="Output JSON report")

    p_run = sub.add_parser("run-oh", help="Run dEQP APK on an OH board and evaluate results")
    p_run.add_argument("--hdc", required=True)
    p_run.add_argument("--serial", required=True)
    p_run.add_argument("--case", default="dEQP-GLES3.info.*", help="dEQP --deqp-case filter")
    p_run.add_argument("--allowlist", type=Path)
    p_run.add_argument("--baseline", type=Path)
    p_run.add_argument("--timeout", type=int, default=300)
    p_run.add_argument("--out-dir", type=Path, required=True)

    args = parser.parse_args(argv)
    allow = (
        {l.strip() for l in args.allowlist.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}
        if args.allowlist
        else None
    )
    base = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None

    if args.cmd == "parse":
        parsed = parse_qpa(args.qpa.read_text(encoding="utf-8", errors="replace"))
        report = evaluate_against_baseline(parsed, allowlist=allow, baseline=base)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"deqp total={report['total']} passed={report['passed']} not_supported={report['not_supported']} "
            f"failed={report['failed']} unexpected={report['unexpected_failure_count']} gate_passed={report['gate_passed']}"
        )
        return 0 if report["gate_passed"] else 1

    if args.cmd == "run-oh":
        args.out_dir.mkdir(parents=True, exist_ok=True)
        qpa_path = args.out_dir / "TestResults.qpa"
        ok, detail = run_deqp_on_oh(args.hdc, args.serial, args.case, qpa_path, timeout_s=args.timeout)
        if not ok:
            print(f"dEQP run failed: {detail}", file=sys.stderr)
            return 2
        parsed = parse_qpa(qpa_path.read_text(encoding="utf-8", errors="replace"))
        report = evaluate_against_baseline(parsed, allowlist=allow, baseline=base)
        (args.out_dir / "deqp-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"deqp total={report['total']} passed={report['passed']} failed={report['failed']} "
            f"unexpected={report['unexpected_failure_count']} gate_passed={report['gate_passed']}"
        )
        return 0 if report["gate_passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
