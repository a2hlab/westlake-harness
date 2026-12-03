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
import os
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


def _find_live_wsl_interop() -> str | None:
    run_wsl = Path("/run/WSL")
    if not run_wsl.is_dir():
        return None
    socks = sorted(run_wsl.glob("*_interop"), key=lambda p: p.stat().st_mtime, reverse=True)
    for sock in socks:
        env = {**os.environ, "WSL_INTEROP": str(sock)}
        try:
            res = subprocess.run(
                ["/mnt/c/Windows/System32/whoami.exe"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                return str(sock)
        except Exception:
            continue
    return None


def _run_tool_cmd(cmd: list[str], *, cwd: Path | None = None, timeout: int = 60, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=False,
    )


def run_deqp_on_oh(
    hdc: str,
    serial: str,
    case_filter: str,
    out_qpa: Path,
    timeout_s: int = 300,
    apk_path: Path | None = None,
    staging_dir: Path | None = None,
) -> tuple[bool, str]:
    """Launch ``com.drawelements.deqp`` on OH with a case filter and pull ``TestResults.qpa``."""
    base = shlex.split(hdc) + ["-t", serial]
    if apk_path is not None and apk_path.is_file():
        remote_dir = "/data/local/tmp/deqp_inst"
        _run_tool_cmd(base + ["shell", f"rm -rf {remote_dir} && mkdir -p {remote_dir}"], timeout=20)
        send_cwd = staging_dir or apk_path.parent
        send_cwd.mkdir(parents=True, exist_ok=True)
        src_name = apk_path.name
        if staging_dir is not None and staging_dir.resolve() != apk_path.parent.resolve():
            import shutil as _shutil
            _shutil.copy2(apk_path, staging_dir / src_name)
        _run_tool_cmd(base + ["file", "send", src_name, f"{remote_dir}/{src_name}"], cwd=send_cwd, timeout=120)
        inst = _run_tool_cmd(base + ["shell", f"bm install -p {remote_dir} 2>&1"], timeout=120)
        _run_tool_cmd(base + ["shell", f"rm -rf {remote_dir}"], timeout=20)
        if "successfully" not in (inst.stdout + inst.stderr).lower():
            return False, f"bm install failed: {(inst.stdout + inst.stderr).strip()[:200]}"

    remote_qpa = "/data/app/el2/100/base/com.drawelements.deqp/files/deqp_results.qpa"
    # dEQP parses argv[0] as the binary name; prefix with "deqp " so --deqp-case is parsed as argv[1].
    cmd_line = f"deqp --deqp-case={case_filter} --deqp-log-filename={remote_qpa}"
    _run_tool_cmd(
        base + ["shell", f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; aa force-stop com.drawelements.deqp >/dev/null 2>&1; rm -f {remote_qpa}"],
        timeout=30,
    )
    launch = _run_tool_cmd(
        base + [
            "shell",
            "aa start -b com.drawelements.deqp -a android.app.NativeActivity "
            f"--ps cmdLine {shlex.quote(cmd_line)}",
        ],
        timeout=30,
    )
    if launch.returncode != 0:
        return False, f"aa start failed: {(launch.stdout + launch.stderr).strip()[:200]}"

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(2.5)
        chk = _run_tool_cmd(
            base + ["shell", f"grep -q '#endSession' {remote_qpa} 2>/dev/null && echo DONE || pidof com.drawelements.deqp com.drawelements.deqp:testercore"],
            timeout=20,
        )
        text = chk.stdout.strip()
        if "DONE" in text or not text:
            break

    out_qpa.parent.mkdir(parents=True, exist_ok=True)
    out_qpa.unlink(missing_ok=True)
    recv_cwd = staging_dir or out_qpa.parent
    recv_cwd.mkdir(parents=True, exist_ok=True)
    staged_qpa = recv_cwd / out_qpa.name
    staged_qpa.unlink(missing_ok=True)
    recv = _run_tool_cmd(
        base + ["file", "recv", remote_qpa, out_qpa.name],
        cwd=recv_cwd,
        timeout=60,
    )
    if recv.returncode != 0 or not staged_qpa.exists():
        # Fallback: copy qpa via shell cat if hdc file recv fails on permission/path
        cat_res = _run_tool_cmd(base + ["shell", f"cat {remote_qpa} 2>/dev/null"], timeout=60)
        if cat_res.stdout.strip():
            out_qpa.write_text(cat_res.stdout.replace("\r", ""), encoding="utf-8")
            return True, "ok (via shell cat)"
        return False, f"failed to pull {remote_qpa}"
    if staged_qpa.resolve() != out_qpa.resolve():
        import shutil as _shutil
        _shutil.copy2(staged_qpa, out_qpa)
    return True, "ok"


def run_deqp_on_android(
    adb: str,
    serial: str,
    case_filter: str,
    out_qpa: Path,
    timeout_s: int = 300,
    apk_path: Path | None = None,
    staging_dir: Path | None = None,
) -> tuple[bool, str]:
    """Launch ``com.drawelements.deqp`` on a native Android oracle over ``adb`` and pull ``TestResults.qpa``."""
    env = dict(os.environ)
    if adb.endswith(".exe"):
        sock = _find_live_wsl_interop()
        if sock:
            env["WSL_INTEROP"] = sock
    base = shlex.split(adb) + ["-s", serial]

    if apk_path is not None and apk_path.is_file():
        send_cwd = staging_dir or apk_path.parent
        send_cwd.mkdir(parents=True, exist_ok=True)
        src_name = apk_path.name
        if staging_dir is not None and staging_dir.resolve() != apk_path.parent.resolve():
            import shutil as _shutil
            _shutil.copy2(apk_path, staging_dir / src_name)
        inst = _run_tool_cmd(
            base + ["install", "-r", "-g", "--bypass-low-target-sdk-block", src_name],
            cwd=send_cwd,
            timeout=120,
            env=env,
        )
        if "success" not in (inst.stdout + inst.stderr).lower():
            return False, f"adb install failed: {(inst.stdout + inst.stderr).strip()[:200]}"

    # Write into app-private external files dir (always writable on Android 11–17 without scoped-storage denial)
    remote_qpa = "/sdcard/Android/data/com.drawelements.deqp/files/deqp_results.qpa"
    cmd_line = f"deqp --deqp-case={case_filter} --deqp-log-filename={remote_qpa}"
    _run_tool_cmd(
        base + [
            "shell",
            f"svc power stayon usb; input keyevent KEYCODE_WAKEUP; am force-stop com.drawelements.deqp; "
            f"mkdir -p /sdcard/Android/data/com.drawelements.deqp/files; rm -f {remote_qpa}",
        ],
        timeout=30,
        env=env,
    )
    launch = _run_tool_cmd(
        base + [
            "shell",
            f"am start -W -n com.drawelements.deqp/android.app.NativeActivity -e cmdLine {shlex.quote(cmd_line)}",
        ],
        timeout=30,
        env=env,
    )
    if launch.returncode != 0 or "Error" in launch.stdout:
        return False, f"am start failed: {(launch.stdout + launch.stderr).strip()[:200]}"

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(2.0)
        chk = _run_tool_cmd(
            base + ["shell", f"grep -q '#endSession' {remote_qpa} 2>/dev/null && echo DONE || pidof com.drawelements.deqp:testercore com.drawelements.deqp"],
            timeout=20,
            env=env,
        )
        text = chk.stdout.strip()
        if "DONE" in text or not text:
            break

    out_qpa.parent.mkdir(parents=True, exist_ok=True)
    out_qpa.unlink(missing_ok=True)
    cat_res = _run_tool_cmd(base + ["shell", f"cat {remote_qpa} 2>/dev/null"], timeout=60, env=env)
    if not cat_res.stdout.strip():
        return False, f"empty or missing {remote_qpa}"
    out_qpa.write_text(cat_res.stdout.replace("\r", ""), encoding="utf-8")
    return True, "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse", help="Parse an existing TestResults.qpa and evaluate gates")
    p_parse.add_argument("--qpa", type=Path, required=True)
    p_parse.add_argument("--allowlist", type=Path, help="Optional newline-separated allowed-failure case names")
    p_parse.add_argument("--baseline", type=Path, help="Optional baseline parsed JSON (e.g. stock Android oracle)")
    p_parse.add_argument("--device-label", default="unknown")
    p_parse.add_argument("--gpu-stack", default="unknown")
    p_parse.add_argument("--suite-name", default="deqp")
    p_parse.add_argument("--out", type=Path, help="Output JSON report")

    p_run = sub.add_parser("run-oh", help="Run dEQP APK on an OH board and evaluate results")
    p_run.add_argument("--hdc", required=True)
    p_run.add_argument("--serial", required=True)
    p_run.add_argument("--apk", type=Path, help="Optional dEQP APK to install via bm install before running")
    p_run.add_argument("--staging-dir", type=Path, help="Optional staging dir for WSL hdc file send/recv")
    p_run.add_argument("--device-label", default="OH")
    p_run.add_argument("--gpu-stack", default="unknown")
    p_run.add_argument("--case", default="dEQP-GLES3.info.*", help="dEQP --deqp-case filter")
    p_run.add_argument("--allowlist", type=Path)
    p_run.add_argument("--baseline", type=Path)
    p_run.add_argument("--timeout", type=int, default=300)
    p_run.add_argument("--out-dir", type=Path, required=True)

    p_and = sub.add_parser("run-android", help="Run dEQP APK on a native Android reference phone over adb")
    p_and.add_argument("--adb", required=True)
    p_and.add_argument("--serial", required=True)
    p_and.add_argument("--apk", type=Path, help="Optional dEQP APK to install via adb install before running")
    p_and.add_argument("--staging-dir", type=Path, help="Optional staging dir for WSL adb.exe")
    p_and.add_argument("--device-label", default="Android-Oracle")
    p_and.add_argument("--gpu-stack", default="adreno-native")
    p_and.add_argument("--case", default="dEQP-GLES3.info.*", help="dEQP --deqp-case filter")
    p_and.add_argument("--allowlist", type=Path)
    p_and.add_argument("--baseline", type=Path)
    p_and.add_argument("--timeout", type=int, default=300)
    p_and.add_argument("--out-dir", type=Path, required=True)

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
        report.update({
            "suite": args.suite_name,
            "device_label": args.device_label,
            "gpu_stack": args.gpu_stack,
            "cases": parsed["cases"],
        })
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"deqp total={report['total']} passed={report['passed']} not_supported={report['not_supported']} "
            f"failed={report['failed']} unexpected={report['unexpected_failure_count']} gate_passed={report['gate_passed']}"
        )
        return 0 if report["gate_passed"] else 1

    if args.cmd in ("run-oh", "run-android"):
        args.out_dir.mkdir(parents=True, exist_ok=True)
        qpa_path = args.out_dir / "TestResults.qpa"
        if args.cmd == "run-oh":
            ok, detail = run_deqp_on_oh(
                args.hdc, args.serial, args.case, qpa_path,
                timeout_s=args.timeout, apk_path=args.apk, staging_dir=args.staging_dir,
            )
        else:
            ok, detail = run_deqp_on_android(
                args.adb, args.serial, args.case, qpa_path,
                timeout_s=args.timeout, apk_path=args.apk, staging_dir=args.staging_dir,
            )
        if not ok:
            print(f"dEQP run failed: {detail}", file=sys.stderr)
            return 2
        parsed = parse_qpa(qpa_path.read_text(encoding="utf-8", errors="replace"))
        report = evaluate_against_baseline(parsed, allowlist=allow, baseline=base)
        report.update({
            "suite": args.case,
            "device_label": args.device_label,
            "gpu_stack": args.gpu_stack,
            "cases": parsed["cases"],
        })
        (args.out_dir / "deqp-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"deqp ({args.device_label}) total={report['total']} passed={report['passed']} "
            f"not_supported={report['not_supported']} failed={report['failed']} "
            f"unexpected={report['unexpected_failure_count']} regressions={report['regressions_vs_baseline_count']} "
            f"gate_passed={report['gate_passed']}"
        )
        return 0 if report["gate_passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
